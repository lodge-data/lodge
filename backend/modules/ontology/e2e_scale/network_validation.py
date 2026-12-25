"""Network projection validation for ontology E2E scale harnesses."""

from __future__ import annotations

from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.core.network.projections.contracts import (
    NETWORK_GRAPH_PROJECTION_ENTITY_TYPES,
    NETWORK_GRAPH_PROJECTION_EXCLUDED_ENTITY_TYPE_PREFIXES,
)
from backend.core.network.projections.signature import network_graph_signature
from backend.core.network.projections.sql import projection_relationship_signature_state
from backend.core.network.projections.sql.stages import (
    prepare_projection_entity_stage,
    prepare_projection_full_refresh_affected_entity_stage,
    prepare_projection_membership_stage,
)
from backend.core.network.projections.world_scope import (
    effective_excluded_entity_types,
)
from backend.core.ontology.branch_scope import current_project_branch_id
from backend.models.projects.projects import Project
from backend.modules.ontology.active_revision_access import (
    active_entity_graph_revision_id,
)


def projection_validation(
    session: Session,
    *,
    project: Project,
    projection: Any,
) -> dict[str, Any]:
    active_revision_id = active_entity_graph_revision_id(session, project_id=project.id)
    excluded_entity_types = effective_excluded_entity_types(
        session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    expected_edges = projection_relationship_signature_state(
        session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_types=NETWORK_GRAPH_PROJECTION_ENTITY_TYPES,
        excluded_entity_types=excluded_entity_types,
        excluded_entity_type_prefixes=NETWORK_GRAPH_PROJECTION_EXCLUDED_ENTITY_TYPE_PREFIXES,
        active_revision_id=active_revision_id,
        affected_only=False,
    ).relationship_count
    expected_nodes = projection_eligible_node_count(session, project)
    current_signature = network_graph_signature(
        session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    return {
        "id": str(projection.id),
        "node_count": projection.node_count,
        "expected_node_count": expected_nodes,
        "edge_count": projection.edge_count,
        "expected_edge_count": expected_edges,
        "graph_signature": projection.graph_signature,
        "current_signature": current_signature,
        "fresh": projection.graph_signature == current_signature,
        "active_entity_graph_revision_id": projection.metadata_json.get(
            "active_entity_graph_revision_id"
        ),
        "expected_active_entity_graph_revision_id": (
            str(active_revision_id) if active_revision_id is not None else None
        ),
        "projection_stage_timings_sec": dict(
            projection.metadata_json.get("projection_stage_timings_sec") or {}
        ),
    }


def projection_eligible_node_count(session: Session, project: Project) -> int:
    active_revision_id = active_entity_graph_revision_id(session, project_id=project.id)
    params: dict[str, object] = {
        "project_id": project.id,
        "tenant_id": project.tenant_id,
        "current_project_branch_id": current_project_branch_id(),
        "entity_types": list(NETWORK_GRAPH_PROJECTION_ENTITY_TYPES),
        "excluded_entity_types": list(
            effective_excluded_entity_types(
                session,
                project_id=project.id,
                tenant_id=project.tenant_id,
            )
        ),
        "excluded_prefixes": list(NETWORK_GRAPH_PROJECTION_EXCLUDED_ENTITY_TYPE_PREFIXES),
        "active_revision_id": active_revision_id,
        "affected_only": False,
    }
    prepare_projection_membership_stage(session, active_revision_id)
    prepare_projection_full_refresh_affected_entity_stage(session)
    prepare_projection_entity_stage(session, params)
    row = session.execute(
        text("SELECT count(*)::bigint FROM network_graph_projection_entities_stage")
    ).one()
    return int(row[0] or 0)


__all__ = ["projection_eligible_node_count", "projection_validation"]
