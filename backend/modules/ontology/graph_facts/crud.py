"""Create, list, and query ontology graph fact proposals."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from typing import Any

from sqlmodel import Session, col, select

from backend.models.base import utcnow
from backend.models.knowledge.entities import EntityRelationship
from backend.models.knowledge.ontology_graph_fact_proposals import (
    GRAPH_FACT_KIND_RELATIONSHIP,
    OntologyGraphFactProposal,
)
from backend.modules.asset_locators import validate_asset_locator
from backend.modules.assets import AssetKind
from backend.modules.ontology.entity_survivors import ids_answering_for
from backend.modules.ontology.graph_facts.keys import (
    _json_safe,
    profile_fact_proposal_key,
    relationship_proposal_key,
)
from backend.modules.ontology.graph_facts.projectors import (
    GRAPH_FACT_MANUAL_PROJECTOR_ID,
)
from backend.modules.ontology.graph_facts.types import (
    GraphFactProposalNotFoundError,
    InvalidGraphFactProposalError,
    ProposalUpsertResult,
)
from backend.modules.ontology.graph_facts.validation import (
    bounded_text,
    clean_optional,
    default_proposal_source_id,
    default_proposal_write_scope,
    nonempty,
    normalize_evidence_locator,
    normalize_source,
    require_entity,
    require_uuid,
    source_projection_run,
    tenant_filter,
    validate_confidence,
    validate_fact_kind,
    validate_relationship_target,
    validate_source_asset,
)
from backend.modules.ontology.projection.contract import (
    REVIEW_STATUS_ACCEPTED,
    REVIEW_STATUS_MANUAL_ASSERTED,
    REVIEW_STATUS_PROPOSED,
    REVIEW_STATUS_REJECTED,
)


def upsert_graph_fact_proposal(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    fact_kind: str,
    proposal_key: str | None = None,
    title: str,
    proposed_payload: Mapping[str, Any] | None = None,
    current_payload: Mapping[str, Any] | None = None,
    rationale: str | None = None,
    protected: bool = True,
    source_asset_kind: AssetKind | str | None = None,
    source_asset_id: uuid.UUID | None = None,
    source_materialization_id: uuid.UUID | None = None,
    source_locator: Mapping[str, Any] | None = None,
    evidence_locator: Mapping[str, Any] | None = None,
    evidence_summary: str | None = None,
    projection_run_id: uuid.UUID | None = None,
    projector_id: str | None = None,
    write_scope: str | None = None,
    confidence: float | None = None,
    target_entity_id: uuid.UUID | None = None,
    from_entity_id: uuid.UUID | None = None,
    to_entity_id: uuid.UUID | None = None,
    relationship_type: str | None = None,
    property_name: str | None = None,
    proposed_value: Any = None,
    current_value: Any = None,
    proposed_by: uuid.UUID | None = None,
    review_policy: Mapping[str, Any] | None = None,
) -> ProposalUpsertResult:
    """Create or refresh one reviewable graph fact proposal."""
    fact_kind = validate_fact_kind(fact_kind)
    validate_confidence(confidence)
    proposed_payload_dict = _json_safe(dict(proposed_payload or {}))
    current_payload_dict = _json_safe(dict(current_payload or {}))
    if fact_kind == GRAPH_FACT_KIND_RELATIONSHIP:
        validate_relationship_target(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
            from_entity_id=from_entity_id,
            to_entity_id=to_entity_id,
            relationship_type=relationship_type,
        )
        proposal_key = proposal_key or relationship_proposal_key(
            from_entity_id=require_uuid(from_entity_id, "from_entity_id"),
            to_entity_id=require_uuid(to_entity_id, "to_entity_id"),
            relationship_type=nonempty(relationship_type, "relationship_type", max_length=64),
            relationship_properties=proposed_payload_dict.get("properties")
            if isinstance(proposed_payload_dict.get("properties"), Mapping)
            else {},
            valid_from=proposed_payload_dict.get("valid_from"),
            valid_to=proposed_payload_dict.get("valid_to"),
            distinct_valid_from=bool(proposed_payload_dict.get("distinct_valid_from", False)),
        )
    else:
        target = require_entity(
            session,
            require_uuid(target_entity_id, "target_entity_id"),
            tenant_id=tenant_id,
            project_id=project_id,
            role="target",
        )
        property_name = nonempty(property_name, "property_name", max_length=256)
        if current_value is None:
            if property_name == "display_name":
                current_value = target.canonical_name
            elif property_name == "summary":
                current_value = target.context_summary
            else:
                current_value = (target.properties or {}).get(property_name)
        proposal_key = proposal_key or profile_fact_proposal_key(
            entity_id=target.id,
            property_name=property_name,
            proposed_value=proposed_value,
        )

    proposal_key = nonempty(proposal_key, "proposal_key", max_length=512)
    source_run = source_projection_run(
        session,
        projection_run_id=projection_run_id,
        tenant_id=tenant_id,
        project_id=project_id,
    )
    source_kind, normalized_source_locator = normalize_source(
        source_asset_kind=source_asset_kind,
        source_locator=source_locator,
    )
    if source_kind is None and source_run is not None:
        source_kind = AssetKind(source_run.source_asset_kind)
        source_asset_id = source_asset_id or source_run.source_asset_id
        source_materialization_id = (
            source_materialization_id or source_run.source_materialization_id
        )
        normalized_source_locator = validate_asset_locator(
            source_kind,
            source_locator or source_run.source_locator,
            role="proposal source_locator",
        )
    if source_kind is None:
        source_kind = AssetKind.ENTITY
    if source_asset_id is None:
        if source_kind != AssetKind.ENTITY:
            raise InvalidGraphFactProposalError("source_asset_id is required")
        source_asset_id = default_proposal_source_id(
            fact_kind=fact_kind,
            target_entity_id=target_entity_id,
            from_entity_id=from_entity_id,
        )
    validate_source_asset(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        source_kind=source_kind,
        source_asset_id=source_asset_id,
    )
    normalized_evidence_locator = normalize_evidence_locator(
        source_kind=source_kind,
        evidence_locator=evidence_locator,
    )
    projector_id_value = clean_optional(projector_id, max_length=160) or (
        source_run.projector_id if source_run is not None else GRAPH_FACT_MANUAL_PROJECTOR_ID
    )
    write_scope_value = clean_optional(write_scope, max_length=256) or (
        source_run.write_scope
        if source_run is not None
        else default_proposal_write_scope(projector_id_value, proposal_key)
    )

    existing = _get_by_key(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        proposal_key=proposal_key,
    )
    if existing is not None and (
        existing.status in {REVIEW_STATUS_ACCEPTED, REVIEW_STATUS_MANUAL_ASSERTED}
        or (existing.status == REVIEW_STATUS_REJECTED and existing.protected)
    ):
        return ProposalUpsertResult(existing, created=False, suppressed=True)

    values = {
        "tenant_id": tenant_id,
        "project_id": project_id,
        "proposal_key": proposal_key,
        "fact_kind": fact_kind,
        "status": REVIEW_STATUS_PROPOSED,
        "protected": protected,
        "title": nonempty(title, "title", max_length=256),
        "rationale": bounded_text(rationale, max_length=4000),
        "proposed_payload": proposed_payload_dict,
        "current_payload": current_payload_dict,
        "review_policy": _json_safe(dict(review_policy or {})),
        "source_asset_kind": source_kind.value,
        "source_asset_id": source_asset_id,
        "source_materialization_id": source_materialization_id,
        "source_locator": normalized_source_locator,
        "evidence_locator": normalized_evidence_locator,
        "evidence_summary": bounded_text(evidence_summary, max_length=4000),
        "projection_run_id": projection_run_id,
        "projector_id": projector_id_value,
        "write_scope": write_scope_value,
        "confidence": confidence,
        "target_entity_id": target_entity_id,
        "from_entity_id": from_entity_id,
        "to_entity_id": to_entity_id,
        "relationship_type": clean_optional(relationship_type, max_length=64),
        "property_name": clean_optional(property_name, max_length=256),
        "proposed_value": _json_safe(proposed_value),
        "current_value": _json_safe(current_value),
        "proposed_by": proposed_by,
        "decided_by": None,
        "decided_at": None,
        "decision_note": None,
    }
    if existing is None:
        proposal = OntologyGraphFactProposal(**values)
        created = True
    else:
        proposal = existing
        for key, value in values.items():
            setattr(proposal, key, value)
        proposal.updated_at = utcnow()
        created = False
    session.add(proposal)
    session.flush()
    return ProposalUpsertResult(proposal, created=created, suppressed=False)


def get_graph_fact_proposal(
    session: Session,
    proposal_id: uuid.UUID,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
) -> OntologyGraphFactProposal:
    """Fetch a proposal in the caller's project and tenant or raise not-found."""
    proposal = session.get(OntologyGraphFactProposal, proposal_id)
    if proposal is None or proposal.tenant_id != tenant_id or proposal.project_id != project_id:
        raise GraphFactProposalNotFoundError("graph fact proposal not found")
    return proposal


def _get_by_key(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    proposal_key: str,
) -> OntologyGraphFactProposal | None:
    stmt = (
        select(OntologyGraphFactProposal)
        .where(col(OntologyGraphFactProposal.project_id) == project_id)
        .where(col(OntologyGraphFactProposal.proposal_key) == proposal_key)
    )
    stmt = tenant_filter(stmt, OntologyGraphFactProposal, tenant_id)
    return session.scalars(stmt).one_or_none()


def list_graph_fact_proposals(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID | None = None,
    status: str | None = None,
    fact_kind: str | None = None,
    entity_id: uuid.UUID | None = None,
    limit: int = 100,
) -> list[OntologyGraphFactProposal]:
    """List proposals newest first.

    ``entity_id`` also matches proposals about entities merged into it whose
    facts it may show, so a merge never hides what was proposed about the
    merged-away record.
    """
    stmt = select(OntologyGraphFactProposal)
    stmt = tenant_filter(stmt, OntologyGraphFactProposal, tenant_id)
    if project_id is not None:
        stmt = stmt.where(col(OntologyGraphFactProposal.project_id) == project_id)
    if status is not None:
        stmt = stmt.where(col(OntologyGraphFactProposal.status) == status)
    if fact_kind is not None:
        stmt = stmt.where(col(OntologyGraphFactProposal.fact_kind) == fact_kind)
    if entity_id is not None:
        entity_ids = ids_answering_for(session, entity_id=entity_id)
        stmt = stmt.where(
            col(OntologyGraphFactProposal.target_entity_id).in_(entity_ids)
            | col(OntologyGraphFactProposal.from_entity_id).in_(entity_ids)
            | col(OntologyGraphFactProposal.to_entity_id).in_(entity_ids)
        )
    stmt = stmt.order_by(col(OntologyGraphFactProposal.created_at).desc()).limit(limit)
    return list(session.scalars(stmt).all())


def proposal_counts_for_entity(
    session: Session,
    *,
    entity_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID | None = None,
) -> dict[str, int]:
    """Return compact proposal counts for entity/profile surfaces."""
    from sqlalchemy import func

    counts = {
        "proposed": 0,
        "accepted": 0,
        "rejected": 0,
        "superseded": 0,
        "manual_asserted": 0,
    }
    entity_ids = ids_answering_for(session, entity_id=entity_id)
    stmt = (
        select(OntologyGraphFactProposal.status, func.count())
        .where(
            col(OntologyGraphFactProposal.target_entity_id).in_(entity_ids)
            | col(OntologyGraphFactProposal.from_entity_id).in_(entity_ids)
            | col(OntologyGraphFactProposal.to_entity_id).in_(entity_ids)
        )
        .group_by(OntologyGraphFactProposal.status)
    )
    stmt = tenant_filter(stmt, OntologyGraphFactProposal, tenant_id)
    if project_id is not None:
        stmt = stmt.where(col(OntologyGraphFactProposal.project_id) == project_id)
    for status, total in session.exec(stmt).all():
        if status in counts:
            counts[status] = int(total or 0)
    return counts


def relationship_proposals(
    session: Session,
    *,
    relationship: EntityRelationship,
    tenant_id: uuid.UUID | None,
    limit: int = 25,
) -> list[OntologyGraphFactProposal]:
    """Return proposals related to a canonical relationship."""
    stmt = (
        select(OntologyGraphFactProposal)
        .where(col(OntologyGraphFactProposal.project_id) == relationship.project_id)
        .where(col(OntologyGraphFactProposal.fact_kind) == GRAPH_FACT_KIND_RELATIONSHIP)
        .where(
            (col(OntologyGraphFactProposal.relationship_id) == relationship.id)
            | (
                (col(OntologyGraphFactProposal.from_entity_id) == relationship.from_entity_id)
                & (col(OntologyGraphFactProposal.to_entity_id) == relationship.to_entity_id)
                & (
                    col(OntologyGraphFactProposal.relationship_type)
                    == relationship.relationship_type
                )
            )
        )
        .order_by(col(OntologyGraphFactProposal.created_at).desc())
        .limit(limit)
    )
    stmt = tenant_filter(stmt, OntologyGraphFactProposal, tenant_id)
    return list(session.scalars(stmt).all())


__all__ = [
    "get_graph_fact_proposal",
    "list_graph_fact_proposals",
    "proposal_counts_for_entity",
    "relationship_proposals",
    "upsert_graph_fact_proposal",
]
