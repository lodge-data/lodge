"""Spatial-proximity linking: an edge from each source entity to every
target entity within the policy's radius.

The feeds that make up "what is going on" arrive with a place and no
edges: a storm has coordinates, not a headline naming the strait beside
it. A ``spatial_proximity`` relationship type turns the declared geo
bindings of its two types into edges, deterministically, with the
distance on each edge. PostGIS measures; without it a pass says so and
writes nothing.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import func, text
from sqlalchemy.exc import DBAPIError, OperationalError, ProgrammingError
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import branch_scope_clause
from backend.core.ontology.branch_visibility import main_owned_clause, main_owned_sql
from backend.core.ontology.registry.relationships import create_relationship
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.relationship_type_definitions import RelationshipTypeDefinition
from backend.modules.assets import AssetKind
from backend.modules.ontology.geo.bindings import geo_bindings_for_project
from backend.modules.ontology.inferred_relationships.candidates import entity_matches_filters
from backend.modules.ontology.insights.nearby import geometry_params, geometry_sql
from backend.modules.ontology.projection.contract import (
    complete_projection_run,
    start_projection_run,
)
from backend.modules.ontology.relationship_types.inference_policy import (
    INFERENCE_MODE_SPATIAL_PROXIMITY,
    normalize_relationship_inference_policy,
)

logger = logging.getLogger(__name__)

#: Sources per type per pass. A pass is bounded so a backfill cannot pin a
#: worker; the schedule's lookback overlaps its cadence, so nothing is lost.
DEFAULT_PASS_LIMIT = 5_000

#: Deterministic: the two positions and the radius are the whole claim.
SPATIAL_PROXIMITY_CONFIDENCE = 0.95


def spatial_proximity_projector_id(relationship_type: str) -> str:
    return f"spatial_proximity:{relationship_type}"


@dataclass
class SpatialProximitySummary:
    relationship_type: str
    sources_scanned: int = 0
    sources_with_neighbours: int = 0
    edges_created: int = 0
    edges_existing: int = 0
    run_id: Optional[uuid.UUID] = None
    details: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "relationship_type": self.relationship_type,
            "sources_scanned": self.sources_scanned,
            "sources_with_neighbours": self.sources_with_neighbours,
            "edges_created": self.edges_created,
            "edges_existing": self.edges_existing,
            "run_id": str(self.run_id) if self.run_id else None,
            **self.details,
        }


def spatial_proximity_relationship_types(
    session: Session, *, project_id: uuid.UUID, tenant_id: uuid.UUID | None
) -> list[RelationshipTypeDefinition]:
    """Enabled relationship types whose policy is ``spatial_proximity``."""
    stmt = (
        select(RelationshipTypeDefinition)
        .where(col(RelationshipTypeDefinition.project_id) == project_id)
        .where(col(RelationshipTypeDefinition.inference_enabled).is_(True))
        .where(col(RelationshipTypeDefinition.deprecated_at).is_(None))
        .where(branch_scope_clause(RelationshipTypeDefinition))
        .order_by(col(RelationshipTypeDefinition.name))
    )
    if tenant_id is None:
        stmt = stmt.where(col(RelationshipTypeDefinition.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(RelationshipTypeDefinition.tenant_id) == tenant_id)
    return [
        row
        for row in session.scalars(stmt).all()
        if normalize_relationship_inference_policy(row.inference_policy).get("mode")
        == INFERENCE_MODE_SPATIAL_PROXIMITY
    ]


def spatial_proximity_projects(session: Session) -> list[tuple[uuid.UUID, uuid.UUID | None]]:
    """Every (project, tenant) with at least one enabled spatial_proximity
    type, for the schedule to walk."""
    stmt = (
        select(RelationshipTypeDefinition.project_id, RelationshipTypeDefinition.tenant_id)
        .where(col(RelationshipTypeDefinition.inference_enabled).is_(True))
        .where(col(RelationshipTypeDefinition.deprecated_at).is_(None))
        .where(
            RelationshipTypeDefinition.inference_policy["mode"].astext
            == INFERENCE_MODE_SPATIAL_PROXIMITY
        )
        .distinct()
    )
    return [(row[0], row[1]) for row in session.execute(stmt).all()]


def _entity_scope(stmt, *, project_id: uuid.UUID, tenant_id: uuid.UUID | None):
    stmt = (
        stmt.where(col(Entity.project_id) == project_id)
        .where(col(Entity.archived_at).is_(None))
        .where(main_owned_clause(Entity))
    )
    if tenant_id is None:
        return stmt.where(col(Entity.tenant_id).is_(None))
    return stmt.where(col(Entity.tenant_id) == tenant_id)


def neighbours_within(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    source_ids: list[uuid.UUID],
    source_sql: str,
    source_params: dict[str, Any],
    target_type: str,
    target_sql: str,
    target_params: dict[str, Any],
    radius_km: float,
) -> list[tuple[uuid.UUID, uuid.UUID, float]]:
    """(source, target, km) for every target of ``target_type`` within
    ``radius_km`` of a source, nearest first per source. Raises the database
    error where PostGIS is absent; the caller decides what that means."""

    sql = f"""
        WITH src AS (
            SELECT s.id, {source_sql} AS g
            FROM entities s
            WHERE s.id = ANY(CAST(:source_ids AS uuid[]))
        ),
        tgt AS (
            SELECT o.id, {target_sql} AS g
            FROM entities o
            WHERE o.project_id = :project_id
              AND o.tenant_id IS NOT DISTINCT FROM :tenant_id
              AND o.archived_at IS NULL
              AND {main_owned_sql("o", table="entities")}
              AND o.entity_type = :target_type
        )
        SELECT src.id, tgt.id, ST_Distance(src.g, tgt.g) / 1000.0 AS km
        FROM src JOIN tgt ON src.id <> tgt.id
        WHERE src.g IS NOT NULL AND tgt.g IS NOT NULL
          AND ST_DWithin(src.g, tgt.g, :radius_m)
        ORDER BY src.id, km
    """
    params = {
        **source_params,
        **target_params,
        "source_ids": [str(value) for value in source_ids],
        "project_id": project_id,
        "tenant_id": tenant_id,
        "target_type": target_type,
        "radius_m": float(radius_km) * 1000.0,
    }
    return [
        (uuid.UUID(str(source)), uuid.UUID(str(target)), float(km))
        for source, target, km in session.execute(text(sql), params).all()
    ]


def link_spatial_proximity(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    relationship_type: RelationshipTypeDefinition,
    since: datetime | None,
    limit: int = DEFAULT_PASS_LIMIT,
    actor_id: uuid.UUID | None = None,
    trigger_kind: str = "schedule",
) -> SpatialProximitySummary:
    """One pass over the newest source entities: an edge per target within
    the radius. ``since`` bounds the sources by the instant they claim for
    themselves (``valid_from``), falling back to when a sync last touched
    them; ``None`` is a backfill over everything. The caller owns the commit."""

    policy = normalize_relationship_inference_policy(relationship_type.inference_policy)
    if policy.get("mode") != INFERENCE_MODE_SPATIAL_PROXIMITY:
        raise ValueError(f"{relationship_type.name!r} is not a spatial_proximity relationship type")
    radius_km = float(policy["radius_km"])
    summary = SpatialProximitySummary(relationship_type=relationship_type.name)
    summary.details["radius_km"] = radius_km
    bindings = geo_bindings_for_project(session, project_id=project_id, tenant_id=tenant_id)
    source_binding = bindings.get(relationship_type.from_entity_type)
    target_binding = bindings.get(relationship_type.to_entity_type)
    if source_binding is None or target_binding is None:
        summary.details["unplaced_type"] = (
            relationship_type.from_entity_type
            if source_binding is None
            else relationship_type.to_entity_type
        )
        return summary
    source_sql = geometry_sql(source_binding, alias="s", params_prefix="s_")
    target_sql = geometry_sql(target_binding, alias="o", params_prefix="o_")
    if source_sql is None or target_sql is None:
        summary.details["unplaced_type"] = (
            relationship_type.from_entity_type
            if source_sql is None
            else relationship_type.to_entity_type
        )
        return summary

    claimed_at = func.coalesce(Entity.valid_from, Entity.updated_at)
    stmt = _entity_scope(
        select(Entity).where(col(Entity.entity_type) == relationship_type.from_entity_type),
        project_id=project_id,
        tenant_id=tenant_id,
    )
    if since is not None:
        stmt = stmt.where(claimed_at >= since)
    stmt = stmt.order_by(claimed_at.desc(), col(Entity.id)).limit(max(1, limit))
    from_filters = policy.get("from_entity_filters") or {}
    to_filters = policy.get("to_entity_filters") or {}
    scanned = list(session.scalars(stmt).all())
    summary.sources_scanned = len(scanned)
    sources = {
        source.id: source
        for source in scanned
        if not from_filters or entity_matches_filters(source, from_filters)
    }
    if from_filters:
        summary.details["sources_filtered_out"] = len(scanned) - len(sources)
    if not sources:
        return summary

    try:
        with session.begin_nested():
            pairs = neighbours_within(
                session,
                project_id=project_id,
                tenant_id=tenant_id,
                source_ids=list(sources),
                source_sql=source_sql,
                source_params=geometry_params(source_binding, params_prefix="s_"),
                target_type=relationship_type.to_entity_type,
                target_sql=target_sql,
                target_params=geometry_params(target_binding, params_prefix="o_"),
                radius_km=radius_km,
            )
    except (ProgrammingError, OperationalError, DBAPIError) as exc:
        # No PostGIS, or a geometry the parser refused: say so and write
        # nothing. The next tick tries again; a missing extension is an
        # operator's problem, not the pass's.
        logger.warning(
            "spatial_proximity unavailable for %s: %s",
            relationship_type.name,
            str(exc).splitlines()[0][:160],
        )
        summary.details["unavailable"] = True
        return summary
    if to_filters and pairs:
        # The targets came back as ids; the filter needs their properties.
        target_ids = {target_id for _, target_id, _ in pairs}
        admitted = {
            row.id
            for row in session.scalars(
                select(Entity).where(col(Entity.id).in_(list(target_ids)))
            ).all()
            if entity_matches_filters(row, to_filters)
        }
        before = len(pairs)
        pairs = [pair for pair in pairs if pair[1] in admitted]
        summary.details["pairs_filtered_out"] = before - len(pairs)
    if not pairs:
        return summary

    existing: set[tuple[uuid.UUID, uuid.UUID]] = {
        (source_id, target_id)
        for source_id, target_id in session.execute(
            select(EntityRelationship.from_entity_id, EntityRelationship.to_entity_id)
            .where(col(EntityRelationship.project_id) == project_id)
            .where(col(EntityRelationship.relationship_type) == relationship_type.name)
            .where(col(EntityRelationship.from_entity_id).in_(list(sources)))
        ).all()
    }
    run, envelope = start_projection_run(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
        # The relationship type IS the source of these edges: its policy says
        # how far "beside" reaches.
        source_asset_kind=AssetKind.RELATIONSHIP,
        source_asset_id=relationship_type.id,
        trigger_kind=trigger_kind,
        projector_id=spatial_proximity_projector_id(relationship_type.name),
        write_scope=spatial_proximity_projector_id(relationship_type.name),
        actor_id=actor_id,
        confidence=SPATIAL_PROXIMITY_CONFIDENCE,
        metadata={
            "mode": INFERENCE_MODE_SPATIAL_PROXIMITY,
            "radius_km": radius_km,
            "since": since.isoformat() if since else None,
            "limit": limit,
        },
    )
    summary.run_id = run.id
    sources_with_neighbours: set[uuid.UUID] = set()
    for source_id, target_id, km in pairs:
        sources_with_neighbours.add(source_id)
        if (source_id, target_id) in existing:
            summary.edges_existing += 1
            continue
        create_relationship(
            session,
            project_id,
            source_id,
            target_id,
            relationship_type.name,
            {"distance_km": round(km, 1), "radius_km": radius_km},
            projection_envelope=envelope,
            valid_from=sources[source_id].valid_from,
        )
        existing.add((source_id, target_id))
        summary.edges_created += 1
    summary.sources_with_neighbours = len(sources_with_neighbours)
    complete_projection_run(session, run, metadata=summary.as_dict())
    return summary


def link_project_spatial_proximity(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    since: datetime | None,
    limit: int = DEFAULT_PASS_LIMIT,
    trigger_kind: str = "schedule",
) -> list[SpatialProximitySummary]:
    """Every enabled spatial_proximity type of one project, one pass each."""
    return [
        link_spatial_proximity(
            session,
            project_id=project_id,
            tenant_id=tenant_id,
            relationship_type=relationship_type,
            since=since,
            limit=limit,
            trigger_kind=trigger_kind,
        )
        for relationship_type in spatial_proximity_relationship_types(
            session, project_id=project_id, tenant_id=tenant_id
        )
    ]


__all__ = [
    "DEFAULT_PASS_LIMIT",
    "SPATIAL_PROXIMITY_CONFIDENCE",
    "SpatialProximitySummary",
    "link_project_spatial_proximity",
    "link_spatial_proximity",
    "neighbours_within",
    "spatial_proximity_projector_id",
    "spatial_proximity_projects",
    "spatial_proximity_relationship_types",
]
