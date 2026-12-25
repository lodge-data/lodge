"""Projection health payloads for ontology scale probes."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import String, bindparam, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlmodel import Session

from backend.core.network.projections import (
    NETWORK_GRAPH_PROJECTION_ENTITY_TYPES,
    NETWORK_GRAPH_PROJECTION_EXCLUDED_ENTITY_TYPE_PREFIXES,
    effective_excluded_entity_types,
    load_network_graph_projection,
    network_graph_signature,
)
from backend.core.network.projections.sql import projection_relationship_signature_state
from backend.core.ontology.branch_scope import (
    branch_resource_overlay_predicate_sql,
    current_project_branch_id,
)
from backend.models.projects.projects import Project


@dataclass(frozen=True)
class ScaleProbeProjectionHealth:
    projection: dict[str, Any]
    failures: list[str]
    relationship_count: int
    latest_relationship_updated_at: Any


def projection_health_payload(
    session: Session,
    project: Project,
    *,
    active_revision_id: uuid.UUID | None,
) -> ScaleProbeProjectionHealth:
    projection = load_network_graph_projection(
        session, project_id=project.id, tenant_id=project.tenant_id
    )
    current_signature = network_graph_signature(
        session, project_id=project.id, tenant_id=project.tenant_id
    )
    projection_status = "missing"
    if projection is not None:
        projection_status = (
            "fresh" if projection.graph_signature == current_signature else "stale"
        )
    excluded_entity_types = effective_excluded_entity_types(
        session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    relationship_state = projection_relationship_signature_state(
        session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_types=NETWORK_GRAPH_PROJECTION_ENTITY_TYPES,
        excluded_entity_types=excluded_entity_types,
        excluded_entity_type_prefixes=NETWORK_GRAPH_PROJECTION_EXCLUDED_ENTITY_TYPE_PREFIXES,
        active_revision_id=active_revision_id,
        affected_only=False,
    )
    expected_revision_id = (
        str(active_revision_id) if active_revision_id is not None else None
    )
    projection_payload = {
        "status": projection_status,
        "current_signature": current_signature,
        "stored_signature": projection.graph_signature if projection is not None else None,
        "id": str(projection.id) if projection is not None else None,
        "node_count": projection.node_count if projection is not None else None,
        "expected_node_count": _projection_eligible_node_count(session, project),
        "edge_count": projection.edge_count if projection is not None else None,
        "expected_edge_count": relationship_state.relationship_count,
        "community_count": projection.community_count if projection is not None else None,
        "updated_at": projection.updated_at if projection is not None else None,
        "active_entity_graph_revision_id": (
            (projection.metadata_json or {}).get("active_entity_graph_revision_id")
            if projection is not None
            else None
        ),
        "expected_active_entity_graph_revision_id": expected_revision_id,
    }
    return ScaleProbeProjectionHealth(
        projection=projection_payload,
        failures=_projection_health_failures(projection_payload),
        relationship_count=relationship_state.relationship_count,
        latest_relationship_updated_at=relationship_state.latest_relationship_updated_at,
    )


def _projection_health_failures(projection: dict[str, Any]) -> list[str]:
    status = str(projection.get("status") or "missing")
    if status == "missing":
        return ["network projection is missing"]
    failures: list[str] = []
    if status != "fresh":
        failures.append(f"network projection status is {status!r}, expected 'fresh'")
    if projection.get("node_count") != projection.get("expected_node_count"):
        failures.append("network projection node count does not match active eligible entities")
    if projection.get("edge_count") != projection.get("expected_edge_count"):
        failures.append("network projection edge count does not match canonical relationships")
    if (
        projection.get("active_entity_graph_revision_id")
        != projection.get("expected_active_entity_graph_revision_id")
    ):
        failures.append("network projection is not tied to the active graph revision")
    return failures


def _projection_eligible_node_count(session: Session, project: Project) -> int:
    stmt = text(
        f"""
        SELECT count(*)::bigint
        FROM entities e
        WHERE e.project_id = :project_id
          AND ((:tenant_id IS NULL AND e.tenant_id IS NULL) OR e.tenant_id = :tenant_id)
          AND e.archived_at IS NULL
          AND {branch_resource_overlay_predicate_sql("e", resource_kind="entity")}
          AND (
            cardinality(:entity_types) = 0
            OR e.entity_type = ANY(:entity_types)
          )
          AND NOT e.entity_type = ANY(:excluded_entity_types)
          AND NOT EXISTS (
            SELECT 1
            FROM unnest(:excluded_prefixes) AS prefix(value)
            WHERE e.entity_type LIKE prefix.value || '%'
          )
        """
    ).bindparams(
        bindparam("tenant_id", type_=PG_UUID(as_uuid=True)),
        bindparam("project_id", type_=PG_UUID(as_uuid=True)),
        bindparam("current_project_branch_id", type_=PG_UUID(as_uuid=True)),
        bindparam("entity_types", type_=ARRAY(String())),
        bindparam("excluded_entity_types", type_=ARRAY(String())),
        bindparam("excluded_prefixes", type_=ARRAY(String())),
    )
    row = session.execute(
        stmt,
        {
            "current_project_branch_id": current_project_branch_id(),
            "project_id": project.id,
            "tenant_id": project.tenant_id,
            "entity_types": list(NETWORK_GRAPH_PROJECTION_ENTITY_TYPES),
            "excluded_entity_types": list(
                effective_excluded_entity_types(
                    session,
                    project_id=project.id,
                    tenant_id=project.tenant_id,
                )
            ),
            "excluded_prefixes": list(NETWORK_GRAPH_PROJECTION_EXCLUDED_ENTITY_TYPE_PREFIXES),
        },
    ).one()
    return int(row[0] or 0)


__all__ = ["ScaleProbeProjectionHealth", "projection_health_payload"]
