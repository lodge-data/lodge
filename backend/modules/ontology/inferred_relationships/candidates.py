"""Candidate and blocker queries for inferred relationship projection."""

from __future__ import annotations

import json
import uuid
from collections.abc import Mapping
from typing import Any

from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import branch_scope_clause
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.ontology_entity_contributions import OntologyEntityContribution
from backend.models.knowledge.ontology_graph_fact_proposals import OntologyGraphFactProposal
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.knowledge.relationship_type_definitions import (
    ENTITY_TYPE_WILDCARD,
    RelationshipTypeDefinition,
)
from backend.modules.ontology.projection.contract import (
    REVIEW_STATUS_ACCEPTED,
    REVIEW_STATUS_MANUAL_ASSERTED,
    REVIEW_STATUS_PROPOSED,
    REVIEW_STATUS_REJECTED,
)
from backend.modules.ontology.relationship_types.inference_policy import (
    INFERENCE_MODE_AGENT,
    normalize_relationship_inference_policy,
)


def enabled_relationship_types(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    relationship_type_names: tuple[str, ...] = (),
) -> list[RelationshipTypeDefinition]:
    stmt = (
        select(RelationshipTypeDefinition)
        .where(col(RelationshipTypeDefinition.project_id) == project_id)
        .where(col(RelationshipTypeDefinition.inference_enabled).is_(True))
        .where(col(RelationshipTypeDefinition.deprecated_at).is_(None))
        .order_by(col(RelationshipTypeDefinition.name), col(RelationshipTypeDefinition.id))
    )
    if relationship_type_names:
        stmt = stmt.where(col(RelationshipTypeDefinition.name).in_(relationship_type_names))
    stmt = tenant_filter(stmt, RelationshipTypeDefinition, tenant_id)
    # Only the model-backed mode belongs to this stage. A text_mention type is
    # enabled too, and is linked by ``ontology.mentions`` instead; sending it
    # here would spend model calls rediscovering exact names.
    return [
        row
        for row in session.scalars(stmt).all()
        if normalize_relationship_inference_policy(row.inference_policy).get("mode")
        == INFERENCE_MODE_AGENT
    ]


def eligible_entities(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_type: str,
    endpoint_limit: int | None,
    filters: Mapping[str, Any],
) -> list[Entity]:
    stmt = (
        select(Entity)
        .where(col(Entity.project_id) == project_id)
        .where(col(Entity.archived_at).is_(None))
        # Keep managed-pipeline test-run sandbox entities out of live
        # inferred-relationship candidates; an in-scope projection still
        # sees its own rows.
        .where(branch_scope_clause(Entity))
        .order_by(col(Entity.canonical_name), col(Entity.id))
    )
    if endpoint_limit is not None:
        stmt = stmt.limit(endpoint_limit)
    stmt = tenant_filter(stmt, Entity, tenant_id)
    if entity_type != ENTITY_TYPE_WILDCARD:
        stmt = stmt.where(col(Entity.entity_type) == entity_type)
    rows = list(session.scalars(stmt).all())
    if not filters:
        return rows
    return [row for row in rows if entity_matches_filters(row, filters)]


def source_evidence_candidate_pairs(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    projection_run: OntologyProjectionRun,
    relationship_type: RelationshipTypeDefinition,
    from_entities: list[Entity],
    to_entities: list[Entity],
) -> list[tuple[Entity, Entity]]:
    """Return relationship candidates that share source evidence.

    Relationship inference should not score the full project cross product.
    The asset materialization border gives us the source asset that just emitted
    ontology evidence, so candidate generation is scoped to entities that were
    mentioned together in the same source locator for that asset.
    """

    from_by_id = {entity.id: entity for entity in from_entities}
    to_by_id = {entity.id: entity for entity in to_entities}
    if not from_by_id or not to_by_id:
        return []

    stmt = (
        select(OntologyEntityContribution)
        .where(col(OntologyEntityContribution.project_id) == project_id)
        .where(
            col(OntologyEntityContribution.source_asset_kind) == projection_run.source_asset_kind
        )
        .where(col(OntologyEntityContribution.source_asset_id) == projection_run.source_asset_id)
        .where(col(OntologyEntityContribution.canonical_entity_id).is_not(None))
    )
    if projection_run.source_materialization_id is not None:
        stmt = stmt.where(
            col(OntologyEntityContribution.source_materialization_id)
            == projection_run.source_materialization_id
        )
    stmt = tenant_filter(stmt, OntologyEntityContribution, tenant_id)

    groups: dict[str, set[uuid.UUID]] = {}
    for contribution in session.scalars(stmt):
        entity_id = contribution.canonical_entity_id
        if entity_id is None:
            continue
        locator = contribution.evidence_locator or contribution.source_locator
        if locator:
            key = json.dumps(locator, sort_keys=True, default=str)
        else:
            key = json.dumps(
                {
                    "source_asset_kind": projection_run.source_asset_kind,
                    "source_asset_id": str(projection_run.source_asset_id),
                },
                sort_keys=True,
            )
        groups.setdefault(key, set()).add(entity_id)

    seen: set[tuple[uuid.UUID, uuid.UUID]] = set()
    pairs: list[tuple[Entity, Entity]] = []
    for entity_ids in groups.values():
        if len(entity_ids) < 2:
            continue
        from_ids = sorted(
            (entity_id for entity_id in entity_ids if entity_id in from_by_id),
            key=str,
        )
        to_ids = sorted((entity_id for entity_id in entity_ids if entity_id in to_by_id), key=str)
        for from_id in from_ids:
            for to_id in to_ids:
                if from_id == to_id:
                    continue
                pair_key = (from_id, to_id)
                if pair_key in seen:
                    continue
                seen.add(pair_key)
                pairs.append((from_by_id[from_id], to_by_id[to_id]))
    return pairs


def optional_int(value: Any) -> int | None:
    if value in (None, ""):
        return None
    return int(value)


def entity_matches_filters(entity: Entity, filters: Mapping[str, Any]) -> bool:
    """Whether the entity passes every filter: a scalar must be equalled, a
    range (``{"min", "max", "allow_missing"}``, as the policy normalises it)
    must contain the property's numeric value -- or, with ``allow_missing``,
    the property may be absent."""
    props = entity.properties or {}
    for key, value in filters.items():
        if isinstance(value, dict):
            if not _in_range(props.get(key), value):
                return False
            continue
        if props.get(key) != value:
            return False
    return True


def _in_range(raw: Any, bounds: Mapping[str, Any]) -> bool:
    if raw is None or raw == "":
        return bool(bounds.get("allow_missing"))
    if isinstance(raw, bool):
        return False
    try:
        number = float(raw)
    except (TypeError, ValueError):
        return False
    if number != number:  # NaN
        return False
    low = bounds.get("min")
    high = bounds.get("max")
    return (low is None or number >= low) and (high is None or number <= high)


def existing_relationship_blocks_pair(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    relationship_type: str,
    from_entity_id: uuid.UUID,
    to_entity_id: uuid.UUID,
) -> bool:
    stmt = (
        select(EntityRelationship.id)
        .where(col(EntityRelationship.project_id) == project_id)
        .where(col(EntityRelationship.relationship_type) == relationship_type)
        .where(col(EntityRelationship.from_entity_id) == from_entity_id)
        .where(col(EntityRelationship.to_entity_id) == to_entity_id)
        # A live inference run must not be blocked by a managed-pipeline
        # test-run sandbox edge; an in-scope run still sees its own rows.
        .where(branch_scope_clause(EntityRelationship))
        .limit(1)
    )
    stmt = tenant_filter(stmt, EntityRelationship, tenant_id)
    return session.execute(stmt).first() is not None


def existing_proposal_blocks_pair(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    proposal_key: str,
) -> bool:
    stmt = (
        select(OntologyGraphFactProposal)
        .where(col(OntologyGraphFactProposal.project_id) == project_id)
        .where(col(OntologyGraphFactProposal.proposal_key) == proposal_key)
        .limit(1)
    )
    stmt = tenant_filter(stmt, OntologyGraphFactProposal, tenant_id)
    row = session.scalars(stmt).first()
    if row is None:
        return False
    if row.status in {
        REVIEW_STATUS_PROPOSED,
        REVIEW_STATUS_ACCEPTED,
        REVIEW_STATUS_MANUAL_ASSERTED,
    }:
        return True
    return row.status == REVIEW_STATUS_REJECTED and bool(row.protected)


def tenant_filter(stmt, model, tenant_id: uuid.UUID | None):
    if tenant_id is None:
        return stmt.where(col(model.tenant_id).is_(None))
    return stmt.where(col(model.tenant_id) == tenant_id)


__all__ = [
    "eligible_entities",
    "enabled_relationship_types",
    "existing_proposal_blocks_pair",
    "existing_relationship_blocks_pair",
    "optional_int",
    "source_evidence_candidate_pairs",
]
