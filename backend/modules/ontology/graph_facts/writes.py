"""Guarded graph writes for accepted graph fact proposals."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from typing import Any

from sqlmodel import Session

from backend.core.ontology.provenance.properties import record_entity_property_provenance
from backend.core.ontology.registry.relationships import create_relationship
from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_graph_fact_proposals import (
    GRAPH_FACT_KIND_RELATIONSHIP,
    OntologyGraphFactProposal,
)
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.modules.assets import AssetKind
from backend.modules.ontology.entity_profiles.service import update_entity_profile_overrides
from backend.modules.ontology.entity_survivors import fold_targets
from backend.modules.ontology.graph_facts.keys import _json_safe
from backend.modules.ontology.graph_facts.projectors import (
    GRAPH_FACT_MANUAL_PROJECTOR_ID,
    GRAPH_FACT_REVIEW_PROJECTOR_ID,
    GRAPH_FACT_REVIEW_STAGE_ORDER,
    GRAPH_FACT_REVIEW_STAGE_STATUSES,
)
from backend.modules.ontology.graph_facts.types import (
    InvalidGraphFactProposalError,
)
from backend.modules.ontology.graph_facts.validation import (
    nonempty,
    require_entity,
    require_uuid,
)
from backend.modules.ontology.operations.object_state import ensure_branch_entities
from backend.modules.ontology.projection.contract import (
    REVIEW_STATUS_MANUAL_ASSERTED,
    ProjectionEnvelope,
    start_projection_run,
)
from backend.modules.ontology.relationship_contributions.service import (
    upsert_relationship_contribution,
)
from backend.modules.ontology.source_writeback.scope import note_manual_edit
from backend.modules.ontology.tabular_mapping.valid_time import parse_valid_time_cell


def accept_relationship_fact(
    session: Session,
    proposal: OntologyGraphFactProposal,
    envelope: ProjectionEnvelope,
) -> None:
    from_entity_id = require_uuid(proposal.from_entity_id, "from_entity_id")
    to_entity_id = require_uuid(proposal.to_entity_id, "to_entity_id")
    relationship_type = nonempty(proposal.relationship_type, "relationship_type", max_length=64)
    properties = relationship_properties(proposal, review_status=envelope.review_status)
    payload = dict(proposal.proposed_payload or {})
    valid_from = parse_valid_time_cell(payload.get("valid_from"), edge="from", label="valid_from")
    valid_to = parse_valid_time_cell(payload.get("valid_to"), edge="to", label="valid_to")
    if valid_from is not None and valid_to is not None and valid_from > valid_to:
        raise InvalidGraphFactProposalError("valid_from must be at or before valid_to")
    endpoints = ensure_branch_entities(
        session,
        [
            require_entity(
                session,
                entity_id,
                tenant_id=proposal.tenant_id,
                project_id=proposal.project_id,
                role=role,
            )
            for role, entity_id in (("from", from_entity_id), ("to", to_entity_id))
        ],
    )
    from_entity_id, to_entity_id = (entity.id for entity in endpoints)
    edge = create_relationship(
        session,
        proposal.project_id,
        from_entity_id,
        to_entity_id,
        relationship_type,
        properties=properties,
        projection_envelope=envelope,
        valid_from=valid_from,
        valid_to=valid_to,
        distinct_valid_from=bool(payload.get("distinct_valid_from", False)),
    )
    edge.properties = {**(edge.properties or {}), **properties}
    session.add(edge)
    contribution = upsert_relationship_contribution(
        session,
        project_id=proposal.project_id,
        relationship=edge,
        contribution_key=proposal.proposal_key,
        relationship_type=relationship_type,
        from_entity_id=from_entity_id,
        to_entity_id=to_entity_id,
        relationship_properties=properties,
        evidence_locator=proposal.evidence_locator,
        evidence_summary=proposal.evidence_summary,
        projection_envelope=envelope,
    )
    proposal.relationship_id = edge.id
    proposal.relationship_contribution_id = contribution.id
    proposal.accepted_payload = {
        "relationship_id": str(edge.id),
        "relationship_contribution_id": str(contribution.id),
        "relationship_type": relationship_type,
        "from_entity_id": str(from_entity_id),
        "to_entity_id": str(to_entity_id),
        "valid_from": valid_from.isoformat() if valid_from is not None else None,
        "valid_to": valid_to.isoformat() if valid_to is not None else None,
        "distinct_valid_from": bool(payload.get("distinct_valid_from", False)),
    }
    session.add(proposal)
    _touch_relationship_endpoints(
        session,
        project_id=proposal.project_id,
        tenant_id=proposal.tenant_id,
        from_entity_id=from_entity_id,
        to_entity_id=to_entity_id,
    )


def accept_profile_fact(
    session: Session,
    proposal: OntologyGraphFactProposal,
    envelope: ProjectionEnvelope,
    *,
    actor_id: uuid.UUID | None,
) -> None:
    # A proposal made before a merge lands on the survivor that now answers
    # for its target, so the accepted value is not stranded on a hidden row.
    target_id = require_uuid(proposal.target_entity_id, "target_entity_id")
    entity = require_entity(
        session,
        fold_targets(session, project_id=proposal.project_id, entity_ids=[target_id])[target_id],
        tenant_id=proposal.tenant_id,
        project_id=proposal.project_id,
        role="target",
    )
    property_name = nonempty(proposal.property_name, "property_name", max_length=256)
    proposed_value = _json_safe(proposal.proposed_value)
    if property_name == "display_name":
        profile = update_entity_profile_overrides(
            session,
            entity,
            actor_id=actor_id,
            # Applying a proposal that was already reviewed and approved. The
            # authorization happened at approval; this is Lodge carrying it out.
            authority="system",
            display_name=str(proposed_value or ""),
        )
        provenance_property = "canonical_name"
    elif property_name == "summary":
        profile = update_entity_profile_overrides(
            session,
            entity,
            actor_id=actor_id,
            # Applying a proposal that was already reviewed and approved. The
            # authorization happened at approval; this is Lodge carrying it out.
            authority="system",
            summary=str(proposed_value or ""),
        )
        provenance_property = "context_summary"
    else:
        previous = dict(entity.properties or {})
        profile = update_entity_profile_overrides(
            session,
            entity,
            actor_id=actor_id,
            # Applying a proposal that was already reviewed and approved. The
            # authorization happened at approval; this is Lodge carrying it out.
            authority="system",
            properties={property_name: proposed_value},
        )
        # An accepted value of a source-backed property is written to its
        # source cell, or the acceptance is refused before anything commits.
        note_manual_edit(
            session,
            entity,
            flat={property_name: proposed_value},
            dated={},
            previous=previous,
            actor_id=actor_id,
        )
        provenance_property = property_name
    if profile is None:
        raise ValueError("The accepted proposal could not materialize its entity profile")
    source_kind = proposal_source_kind(proposal)
    source_id = proposal_source_id(proposal)
    record_entity_property_provenance(
        session,
        project_id=proposal.project_id,
        entity_id=entity.id,
        property_name=provenance_property,
        value=proposed_value,
        source_kind=source_kind,
        source_id=source_id,
        tenant_id=proposal.tenant_id,
        source_locator=proposal.evidence_locator or proposal.source_locator,
        emitter={"kind": "graph_fact_review", "proposal_id": str(proposal.id)},
        confidence=proposal.confidence,
        projection_envelope=envelope,
    )
    proposal.target_entity_id = entity.id
    proposal.accepted_payload = {
        "entity_id": str(entity.id),
        "profile_id": str(profile.id),
        "property_name": property_name,
        "provenance_property": provenance_property,
    }
    session.add(proposal)


def acceptance_envelope(
    session: Session,
    proposal: OntologyGraphFactProposal,
    *,
    tenant_id: uuid.UUID | None,
    actor_id: uuid.UUID | None,
    review_status: str,
) -> tuple[ProjectionEnvelope, OntologyProjectionRun]:
    if proposal.projection_run_id is not None:
        with session.no_autoflush:
            source_run = session.get(OntologyProjectionRun, proposal.projection_run_id)
        if source_run is None:
            raise InvalidGraphFactProposalError(
                "projection_run_id does not belong to this project and tenant"
            )
        if source_run.tenant_id != tenant_id or source_run.project_id != proposal.project_id:
            raise InvalidGraphFactProposalError(
                "projection_run_id does not belong to this project and tenant"
            )
        projector_id = proposal.projector_id or (
            GRAPH_FACT_MANUAL_PROJECTOR_ID
            if review_status == REVIEW_STATUS_MANUAL_ASSERTED
            else GRAPH_FACT_REVIEW_PROJECTOR_ID
        )
        source_kind = AssetKind(source_run.source_asset_kind)
        source_id = source_run.source_asset_id
        source_materialization_id = source_run.source_materialization_id
        source_locator = source_run.source_locator
        if proposal.source_asset_kind is not None and proposal.source_asset_id is not None:
            source_kind = AssetKind(proposal.source_asset_kind)
            source_id = proposal.source_asset_id
            source_materialization_id = proposal.source_materialization_id
            source_locator = proposal.source_locator
        run, envelope = start_projection_run(
            session,
            tenant_id=tenant_id,
            project_id=proposal.project_id,
            source_asset_kind=source_kind,
            source_asset_id=source_id,
            source_materialization_id=source_materialization_id,
            source_locator=source_locator,
            policy_id=source_run.policy_id,
            trigger_kind="manual_assertion"
            if review_status == REVIEW_STATUS_MANUAL_ASSERTED
            else "review_decision",
            projector_id=projector_id,
            write_scope=proposal.write_scope or f"{projector_id}:{proposal.id}",
            actor_id=actor_id,
            confidence=proposal.confidence,
            review_status=review_status,
            metadata={
                "source_projection_run_id": str(source_run.id),
                "graph_fact_proposal_id": str(proposal.id),
                "projection_stage_order": GRAPH_FACT_REVIEW_STAGE_ORDER,
            },
            stage_statuses=GRAPH_FACT_REVIEW_STAGE_STATUSES,
        )
        return envelope, run

    source_kind = proposal_source_kind(proposal)
    source_id = proposal_source_id(proposal)
    projector_id = proposal.projector_id or (
        GRAPH_FACT_MANUAL_PROJECTOR_ID
        if review_status == REVIEW_STATUS_MANUAL_ASSERTED
        else GRAPH_FACT_REVIEW_PROJECTOR_ID
    )
    write_scope = proposal.write_scope or f"{projector_id}:{proposal.id}"
    run, envelope = start_projection_run(
        session,
        tenant_id=tenant_id,
        project_id=proposal.project_id,
        source_asset_kind=source_kind,
        source_asset_id=source_id,
        source_materialization_id=proposal.source_materialization_id,
        source_locator=proposal.source_locator,
        trigger_kind="manual_assertion"
        if review_status == REVIEW_STATUS_MANUAL_ASSERTED
        else "review_decision",
        projector_id=projector_id,
        write_scope=write_scope,
        actor_id=actor_id,
        confidence=proposal.confidence,
        review_status=review_status,
        metadata={
            "graph_fact_proposal_id": str(proposal.id),
            "fact_kind": proposal.fact_kind,
            "projection_stage_order": GRAPH_FACT_REVIEW_STAGE_ORDER,
        },
        stage_statuses=GRAPH_FACT_REVIEW_STAGE_STATUSES,
    )
    return envelope, run


def proposal_source_kind(proposal: OntologyGraphFactProposal) -> AssetKind:
    if proposal.source_asset_kind:
        return AssetKind(proposal.source_asset_kind)
    return AssetKind.ENTITY


def proposal_source_id(proposal: OntologyGraphFactProposal) -> uuid.UUID:
    if proposal.source_asset_id is not None:
        return proposal.source_asset_id
    if proposal.fact_kind == GRAPH_FACT_KIND_RELATIONSHIP:
        return require_uuid(proposal.from_entity_id, "from_entity_id")
    return require_uuid(proposal.target_entity_id, "target_entity_id")


def _touch_relationship_endpoints(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    from_entity_id: uuid.UUID,
    to_entity_id: uuid.UUID,
) -> None:
    """Keep entity read models fresh when accepted graph edges change them."""

    now = utcnow()
    for entity_id in {from_entity_id, to_entity_id}:
        entity = session.get(Entity, entity_id)
        if entity is None:
            continue
        if entity.project_id != project_id or entity.tenant_id != tenant_id:
            continue
        entity.updated_at = now
        session.add(entity)


def relationship_properties(
    proposal: OntologyGraphFactProposal,
    *,
    review_status: str,
) -> dict[str, Any]:
    payload = dict(proposal.proposed_payload or {})
    raw = payload.get("properties")
    properties = dict(raw) if isinstance(raw, Mapping) else {}
    properties["_review"] = {
        "proposal_id": str(proposal.id),
        "proposal_key": proposal.proposal_key,
        "status": review_status,
    }
    return _json_safe(properties)


def accepted_payload_summary(proposal: OntologyGraphFactProposal) -> dict[str, Any]:
    payload = dict(proposal.accepted_payload or {})
    payload["fact_kind"] = proposal.fact_kind
    return payload


__all__ = [
    "accept_profile_fact",
    "accept_relationship_fact",
    "acceptance_envelope",
    "accepted_payload_summary",
]
