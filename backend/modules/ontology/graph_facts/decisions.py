"""Decision transitions and graph writes for graph fact proposals."""

from __future__ import annotations

import uuid

from sqlmodel import Session, col, select

from backend.models.base import utcnow
from backend.models.knowledge.ontology_graph_fact_proposals import (
    GRAPH_FACT_KIND_PROFILE_FACT,
    GRAPH_FACT_KIND_RELATIONSHIP,
    OntologyGraphFactProposal,
)
from backend.modules.assets import AssetKind
from backend.modules.ontology.graph_facts.crud import (
    get_graph_fact_proposal,
    upsert_graph_fact_proposal,
)
from backend.modules.ontology.graph_facts.types import (
    InvalidGraphFactProposalError,
)
from backend.modules.ontology.graph_facts.validation import (
    bounded_text,
    tenant_filter,
)
from backend.modules.ontology.graph_facts.writes import (
    accept_profile_fact,
    accept_relationship_fact,
    acceptance_envelope,
    accepted_payload_summary,
)
from backend.modules.ontology.projection.contract import (
    PROJECTION_RUN_STATUS_COMPLETED,
    PROJECTION_RUN_STATUS_FAILED,
    REVIEW_STATUS_ACCEPTED,
    REVIEW_STATUS_MANUAL_ASSERTED,
    REVIEW_STATUS_PROPOSED,
    REVIEW_STATUS_REJECTED,
    REVIEW_STATUS_SUPERSEDED,
    complete_projection_run,
    mark_projection_stage,
)
from backend.modules.ontology.relationship_contributions.service import (
    remove_relationship_contribution,
)


def accept_graph_fact_proposal(
    session: Session,
    proposal_id: uuid.UUID,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    actor_id: uuid.UUID | None,
    note: str | None = None,
    manual_assertion: bool = False,
) -> OntologyGraphFactProposal:
    """Accept a proposal and write the graph fact through the guarded boundary."""
    proposal = get_graph_fact_proposal(
        session,
        proposal_id,
        tenant_id=tenant_id,
        project_id=project_id,
    )
    if proposal.status != REVIEW_STATUS_PROPOSED:
        raise InvalidGraphFactProposalError(
            f"proposal {proposal.id} is {proposal.status}; only proposed facts can be accepted"
        )
    terminal_status = REVIEW_STATUS_MANUAL_ASSERTED if manual_assertion else REVIEW_STATUS_ACCEPTED
    envelope, run = acceptance_envelope(
        session,
        proposal,
        tenant_id=tenant_id,
        actor_id=actor_id,
        review_status=terminal_status,
    )
    try:
        if proposal.fact_kind == GRAPH_FACT_KIND_RELATIONSHIP:
            accept_relationship_fact(session, proposal, envelope)
        elif proposal.fact_kind == GRAPH_FACT_KIND_PROFILE_FACT:
            accept_profile_fact(session, proposal, envelope, actor_id=actor_id)
        else:
            raise InvalidGraphFactProposalError(f"unsupported fact kind {proposal.fact_kind!r}")
        proposal.status = terminal_status
        proposal.decided_by = actor_id
        proposal.decided_at = utcnow()
        proposal.decision_note = bounded_text(note, max_length=4000)
        session.add(proposal)
        _supersede_sibling_proposals(session, accepted=proposal, actor_id=actor_id)
        mark_projection_stage(
            session,
            run,
            stage="review_decisions",
            status="completed",
            details={
                "proposal_id": str(proposal.id),
                "decision": terminal_status,
                "fact_kind": proposal.fact_kind,
            },
        )
        mark_projection_stage(
            session,
            run,
            stage="graph_writes",
            status="completed",
            details=accepted_payload_summary(proposal),
        )
        complete_projection_run(
            session,
            run,
            status=PROJECTION_RUN_STATUS_COMPLETED,
            metadata={
                "graph_fact_proposal_id": str(proposal.id),
                "graph_fact_status": terminal_status,
            },
        )
    except Exception as exc:
        complete_projection_run(
            session,
            run,
            status=PROJECTION_RUN_STATUS_FAILED,
            failure_summary=str(exc)[:500],
        )
        raise
    session.flush()
    return proposal


def reject_graph_fact_proposal(
    session: Session,
    proposal_id: uuid.UUID,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    actor_id: uuid.UUID | None,
    note: str | None = None,
    protected: bool = True,
) -> OntologyGraphFactProposal:
    """Reject a proposal and optionally protect the key from duplicate reproposal."""
    proposal = get_graph_fact_proposal(
        session,
        proposal_id,
        tenant_id=tenant_id,
        project_id=project_id,
    )
    if proposal.status != REVIEW_STATUS_PROPOSED:
        raise InvalidGraphFactProposalError(
            f"proposal {proposal.id} is {proposal.status}; only proposed facts can be rejected"
        )
    proposal.status = REVIEW_STATUS_REJECTED
    proposal.protected = protected
    proposal.decided_by = actor_id
    proposal.decided_at = utcnow()
    proposal.decision_note = bounded_text(note, max_length=4000)
    session.add(proposal)
    session.flush()
    return proposal


def repair_accepted_graph_fact_proposal(
    session: Session,
    proposal_id: uuid.UUID,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    actor_id: uuid.UUID | None,
    note: str | None = None,
    resolved_outcome: str = "distinct",
) -> OntologyGraphFactProposal:
    """Retract one accepted relationship fact while retaining its audit record."""

    proposal = get_graph_fact_proposal(
        session,
        proposal_id,
        tenant_id=tenant_id,
        project_id=project_id,
    )
    if proposal.status not in {REVIEW_STATUS_ACCEPTED, REVIEW_STATUS_MANUAL_ASSERTED}:
        raise InvalidGraphFactProposalError(
            f"proposal {proposal.id} is {proposal.status}; only accepted facts can be repaired"
        )
    if proposal.fact_kind != GRAPH_FACT_KIND_RELATIONSHIP:
        raise InvalidGraphFactProposalError(
            "accepted profile facts require a replacement value and cannot be "
            "retracted as a relationship"
        )
    if proposal.relationship_contribution_id is None:
        raise InvalidGraphFactProposalError(
            "accepted relationship fact has no attributable contribution"
        )
    allowed_outcomes = {
        "distinct",
        "specialization_left_to_right",
        "specialization_right_to_left",
    }
    if resolved_outcome not in allowed_outcomes:
        raise InvalidGraphFactProposalError("unsupported relationship repair outcome")
    original_status = proposal.status
    relationship_id, relationship_deleted = remove_relationship_contribution(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        contribution_id=proposal.relationship_contribution_id,
    )
    proposal.status = REVIEW_STATUS_REJECTED
    proposal.protected = True
    proposal.decided_by = actor_id
    proposal.decided_at = utcnow()
    proposal.decision_note = bounded_text(note, max_length=4000)
    proposal.review_policy = {
        **dict(proposal.review_policy or {}),
        "resolution_disposition": "corrected",
        "resolved_outcome": resolved_outcome,
        "original_status": original_status,
        "retracted_relationship_id": str(relationship_id) if relationship_id else None,
        "relationship_deleted": relationship_deleted,
        "repaired_at": proposal.decided_at.isoformat(),
    }
    session.add(proposal)
    session.flush()
    if resolved_outcome != "distinct":
        replacement = _accept_specialization_replacement(
            session,
            original=proposal,
            resolved_outcome=resolved_outcome,
            actor_id=actor_id,
            note=note,
        )
        proposal.review_policy = {
            **dict(proposal.review_policy or {}),
            "replacement_proposal_id": str(replacement.id),
            "replacement_relationship_id": (
                str(replacement.relationship_id) if replacement.relationship_id else None
            ),
        }
        session.add(proposal)
        session.flush()
    return proposal


def _accept_specialization_replacement(
    session: Session,
    *,
    original: OntologyGraphFactProposal,
    resolved_outcome: str,
    actor_id: uuid.UUID | None,
    note: str | None,
) -> OntologyGraphFactProposal:
    endpoint_ids = sorted((original.from_entity_id, original.to_entity_id), key=str)
    if any(entity_id is None for entity_id in endpoint_ids):
        raise InvalidGraphFactProposalError("specialization repair requires both endpoints")
    left_id, right_id = endpoint_ids
    if resolved_outcome == "specialization_left_to_right":
        from_entity_id, to_entity_id = left_id, right_id
    else:
        from_entity_id, to_entity_id = right_id, left_id
    if from_entity_id == original.from_entity_id and to_entity_id == original.to_entity_id:
        raise InvalidGraphFactProposalError(
            "specialization replacement must change the relationship direction"
        )
    result = upsert_graph_fact_proposal(
        session,
        tenant_id=original.tenant_id,
        project_id=original.project_id,
        fact_kind=GRAPH_FACT_KIND_RELATIONSHIP,
        title=f"Corrected specialization from {from_entity_id} to {to_entity_id}",
        proposed_payload={
            "properties": {
                "m3_adjudication": {
                    "decision": "operator_correction",
                    "corrected_proposal_id": str(original.id),
                }
            }
        },
        rationale=note or "Operator corrected the specialization direction.",
        protected=True,
        source_asset_kind=AssetKind.ENTITY,
        source_asset_id=from_entity_id,
        projector_id=original.projector_id,
        write_scope=f"{original.projector_id or 'graph_fact_repair'}:repair:{original.id}",
        confidence=1.0,
        from_entity_id=from_entity_id,
        to_entity_id=to_entity_id,
        relationship_type=original.relationship_type,
        proposed_by=actor_id,
        review_policy={
            "schema": "lodge.identity_resolution.specialization_correction.v1",
            "corrected_proposal_id": str(original.id),
            "resolved_outcome": resolved_outcome,
        },
    )
    if result.suppressed:
        if result.proposal.status not in {REVIEW_STATUS_ACCEPTED, REVIEW_STATUS_MANUAL_ASSERTED}:
            raise InvalidGraphFactProposalError(
                "corrected specialization is blocked by an existing terminal proposal"
            )
        return result.proposal
    return accept_graph_fact_proposal(
        session,
        result.proposal.id,
        tenant_id=original.tenant_id,
        project_id=original.project_id,
        actor_id=actor_id,
        note=note,
        manual_assertion=True,
    )


def supersede_graph_fact_proposal(
    session: Session,
    proposal_id: uuid.UUID,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    actor_id: uuid.UUID | None,
    note: str | None = None,
    superseded_by_id: uuid.UUID | None = None,
) -> OntologyGraphFactProposal:
    """Mark a still-auditable proposal as superseded."""
    proposal = get_graph_fact_proposal(
        session,
        proposal_id,
        tenant_id=tenant_id,
        project_id=project_id,
    )
    if proposal.status not in {REVIEW_STATUS_PROPOSED, REVIEW_STATUS_REJECTED}:
        raise InvalidGraphFactProposalError(
            f"proposal {proposal.id} is {proposal.status}; it cannot be superseded"
        )
    if superseded_by_id is not None:
        superseding = get_graph_fact_proposal(
            session,
            superseded_by_id,
            tenant_id=tenant_id,
            project_id=project_id,
        )
        if superseding.project_id != proposal.project_id:
            raise InvalidGraphFactProposalError("superseded_by_id must belong to the same project")
    proposal.status = REVIEW_STATUS_SUPERSEDED
    proposal.decided_by = actor_id
    proposal.decided_at = utcnow()
    proposal.decision_note = bounded_text(note, max_length=4000)
    proposal.superseded_by_id = superseded_by_id
    session.add(proposal)
    session.flush()
    return proposal


def _supersede_sibling_proposals(
    session: Session,
    *,
    accepted: OntologyGraphFactProposal,
    actor_id: uuid.UUID | None,
) -> None:
    stmt = (
        select(OntologyGraphFactProposal)
        .where(col(OntologyGraphFactProposal.id) != accepted.id)
        .where(col(OntologyGraphFactProposal.project_id) == accepted.project_id)
        .where(col(OntologyGraphFactProposal.fact_kind) == accepted.fact_kind)
        .where(col(OntologyGraphFactProposal.status) == REVIEW_STATUS_PROPOSED)
    )
    stmt = tenant_filter(stmt, OntologyGraphFactProposal, accepted.tenant_id)
    if accepted.fact_kind == GRAPH_FACT_KIND_RELATIONSHIP:
        stmt = (
            stmt.where(col(OntologyGraphFactProposal.from_entity_id) == accepted.from_entity_id)
            .where(col(OntologyGraphFactProposal.to_entity_id) == accepted.to_entity_id)
            .where(col(OntologyGraphFactProposal.relationship_type) == accepted.relationship_type)
        )
    else:
        stmt = stmt.where(
            col(OntologyGraphFactProposal.target_entity_id) == accepted.target_entity_id
        ).where(col(OntologyGraphFactProposal.property_name) == accepted.property_name)
    now = utcnow()
    for proposal in session.scalars(stmt).all():
        proposal.status = REVIEW_STATUS_SUPERSEDED
        proposal.decided_by = actor_id
        proposal.decided_at = now
        proposal.decision_note = f"Superseded by accepted proposal {accepted.id}"
        proposal.superseded_by_id = accepted.id
        session.add(proposal)


__all__ = [
    "accept_graph_fact_proposal",
    "reject_graph_fact_proposal",
    "repair_accepted_graph_fact_proposal",
    "supersede_graph_fact_proposal",
]
