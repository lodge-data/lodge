"""Network projection edge/node endpoint integrity collectors for ontology path audits."""

from __future__ import annotations

from typing import Any

from sqlmodel import Session

from backend.core.network.projections import effective_excluded_entity_types
from backend.models.projects.projects import Project
from backend.modules.ontology.e2e_path_audit.projection.network.sql_helpers import (
    _projection_entity_eligible_sql,
    _projection_node_coverage_params,
)
from backend.modules.ontology.e2e_path_audit.shared import one, row_dict, tenant_predicate_sql


def network_projection_edge_integrity_payload(
    session: Session,
    project: Project,
    *,
    projection_id: Any | None,
    node_coverage: dict[str, Any] | None = None,
    projection_node_count: int | None = None,
    projection_edge_count: int | None = None,
) -> dict[str, Any]:
    """Report materialized projection edge endpoint integrity."""

    edge_counts = row_dict(_network_projection_edge_counts(session, project, projection_id))
    if _node_coverage_fast_path_is_exact(
        edge_counts,
        node_coverage=node_coverage,
        projection_node_count=projection_node_count,
        projection_edge_count=projection_edge_count,
    ):
        return {
            **edge_counts,
            "missing_source_node_edges": 0,
            "missing_target_node_edges": 0,
            "missing_endpoint_edges": 0,
            "archived_endpoint_edges": 0,
            "cross_scope_endpoint_edges": 0,
            "policy_excluded_endpoint_edges": 0,
        }
    edge_node = row_dict(_network_projection_edge_node_integrity(session, project, projection_id))
    node_entity = row_dict(
        _network_projection_node_entity_integrity(session, project, projection_id)
    )
    if _edge_integrity_fast_path_is_exact(edge_node, node_entity):
        return {
            **edge_node,
            "missing_endpoint_edges": 0,
            "archived_endpoint_edges": 0,
            "cross_scope_endpoint_edges": 0,
            "policy_excluded_endpoint_edges": 0,
        }
    return _network_projection_edge_integrity_exact_payload(
        session,
        project,
        projection_id=projection_id,
    )


def network_projection_node_integrity_payload(
    session: Session,
    project: Project,
    *,
    projection_id: Any | None,
) -> dict[str, Any]:
    """Report projected node rows that no longer point at active eligible entities."""

    return row_dict(_network_projection_node_entity_integrity(session, project, projection_id))


def _network_projection_edge_counts(
    session: Session,
    project: Project,
    projection_id: Any | None,
) -> Any:
    return one(
        session,
        f"""
        SELECT
            count(*)::bigint AS projected_edges,
            count(*) FILTER (WHERE edge.from_entity_id = edge.to_entity_id)::bigint
                AS self_loop_edges
        FROM network_graph_projection_edges edge
        JOIN network_graph_projections projection
          ON projection.id = edge.projection_id
        WHERE :projection_id IS NOT NULL
          AND edge.projection_id = :projection_id
          AND projection.project_id = :project_id
          AND {tenant_predicate_sql("projection")}
        """,
        project,
        _projection_node_coverage_params(
            projection_id=projection_id,
            excluded_entity_types=effective_excluded_entity_types(
                session, project_id=project.id, tenant_id=project.tenant_id
            ),
        ),
    )


def _network_projection_edge_node_integrity(
    session: Session,
    project: Project,
    projection_id: Any | None,
) -> Any:
    return one(
        session,
        f"""
        SELECT
            count(*)::bigint AS projected_edges,
            count(*) FILTER (WHERE edge.from_entity_id = edge.to_entity_id)::bigint
                AS self_loop_edges,
            count(*) FILTER (WHERE source_node.entity_id IS NULL)::bigint
                AS missing_source_node_edges,
            count(*) FILTER (WHERE target_node.entity_id IS NULL)::bigint
                AS missing_target_node_edges
        FROM network_graph_projection_edges edge
        JOIN network_graph_projections projection
          ON projection.id = edge.projection_id
        LEFT JOIN network_graph_projection_nodes source_node
          ON source_node.projection_id = edge.projection_id
         AND source_node.entity_id = edge.from_entity_id
        LEFT JOIN network_graph_projection_nodes target_node
          ON target_node.projection_id = edge.projection_id
         AND target_node.entity_id = edge.to_entity_id
        WHERE :projection_id IS NOT NULL
          AND edge.projection_id = :projection_id
          AND projection.project_id = :project_id
          AND {tenant_predicate_sql("projection")}
        """,
        project,
        _projection_node_coverage_params(
            projection_id=projection_id,
            excluded_entity_types=effective_excluded_entity_types(
                session, project_id=project.id, tenant_id=project.tenant_id
            ),
        ),
    )


def _network_projection_node_entity_integrity(
    session: Session,
    project: Project,
    projection_id: Any | None,
) -> Any:
    return one(
        session,
        f"""
        SELECT
            count(*) FILTER (WHERE entity.id IS NULL)::bigint
                AS missing_endpoint_nodes,
            count(*) FILTER (WHERE entity.archived_at IS NOT NULL)::bigint
                AS archived_endpoint_nodes,
            count(*) FILTER (
                WHERE entity.id IS NOT NULL
                  AND (
                    entity.project_id != :project_id
                    OR NOT ({tenant_predicate_sql("entity")})
                  )
            )::bigint AS cross_scope_endpoint_nodes,
            count(*) FILTER (
                WHERE entity.id IS NOT NULL
                  AND NOT {_projection_entity_eligible_sql("entity")}
            )::bigint AS policy_excluded_endpoint_nodes
        FROM network_graph_projection_nodes node
        JOIN network_graph_projections projection
          ON projection.id = node.projection_id
        LEFT JOIN entities entity ON entity.id = node.entity_id
        WHERE :projection_id IS NOT NULL
          AND node.projection_id = :projection_id
          AND projection.project_id = :project_id
          AND {tenant_predicate_sql("projection")}
        """,
        project,
        _projection_node_coverage_params(
            projection_id=projection_id,
            excluded_entity_types=effective_excluded_entity_types(
                session, project_id=project.id, tenant_id=project.tenant_id
            ),
        ),
    )


def _edge_integrity_fast_path_is_exact(
    edge_node: dict[str, Any],
    node_entity: dict[str, Any],
) -> bool:
    return (
        int(edge_node.get("missing_source_node_edges") or 0) == 0
        and int(edge_node.get("missing_target_node_edges") or 0) == 0
        and int(node_entity.get("missing_endpoint_nodes") or 0) == 0
        and int(node_entity.get("archived_endpoint_nodes") or 0) == 0
        and int(node_entity.get("cross_scope_endpoint_nodes") or 0) == 0
        and int(node_entity.get("policy_excluded_endpoint_nodes") or 0) == 0
    )


def _node_coverage_fast_path_is_exact(
    edge_node: dict[str, Any],
    *,
    node_coverage: dict[str, Any] | None,
    projection_node_count: int | None,
    projection_edge_count: int | None,
) -> bool:
    if int(edge_node.get("projected_edges") or 0) != 0:
        return False
    if (
        node_coverage is None
        or projection_node_count is None
        or projection_edge_count is None
    ):
        return False
    totals = node_coverage.get("totals") or {}
    return (
        int(edge_node.get("projected_edges") or 0) == int(projection_edge_count)
        and int(edge_node.get("self_loop_edges") or 0) == 0
        and int(totals.get("projected_nodes") or 0) == int(projection_node_count)
        and int(totals.get("projected_excluded_nodes") or 0) == 0
    )


def _network_projection_edge_integrity_exact_payload(
    session: Session,
    project: Project,
    *,
    projection_id: Any | None,
) -> dict[str, Any]:
    row = one(
        session,
        f"""
        SELECT
            count(*)::bigint AS projected_edges,
            count(*) FILTER (WHERE edge.from_entity_id = edge.to_entity_id)::bigint
                AS self_loop_edges,
            count(*) FILTER (WHERE source_node.entity_id IS NULL)::bigint
                AS missing_source_node_edges,
            count(*) FILTER (WHERE target_node.entity_id IS NULL)::bigint
                AS missing_target_node_edges,
            count(*) FILTER (WHERE source_entity.id IS NULL OR target_entity.id IS NULL)::bigint
                AS missing_endpoint_edges,
            count(*) FILTER (
                WHERE source_entity.archived_at IS NOT NULL
                   OR target_entity.archived_at IS NOT NULL
            )::bigint AS archived_endpoint_edges,
            count(*) FILTER (
                WHERE source_entity.id IS NOT NULL
                  AND target_entity.id IS NOT NULL
                  AND (
                    source_entity.project_id != :project_id
                    OR target_entity.project_id != :project_id
                    OR NOT ({tenant_predicate_sql("source_entity")})
                    OR NOT ({tenant_predicate_sql("target_entity")})
                  )
            )::bigint AS cross_scope_endpoint_edges,
            count(*) FILTER (
                WHERE source_entity.id IS NOT NULL
                  AND target_entity.id IS NOT NULL
                  AND (
                    NOT {_projection_entity_eligible_sql("source_entity")}
                    OR NOT {_projection_entity_eligible_sql("target_entity")}
                  )
            )::bigint AS policy_excluded_endpoint_edges
        FROM network_graph_projection_edges edge
        JOIN network_graph_projections projection
          ON projection.id = edge.projection_id
        LEFT JOIN network_graph_projection_nodes source_node
          ON source_node.projection_id = edge.projection_id
         AND source_node.entity_id = edge.from_entity_id
        LEFT JOIN network_graph_projection_nodes target_node
          ON target_node.projection_id = edge.projection_id
         AND target_node.entity_id = edge.to_entity_id
        LEFT JOIN entities source_entity ON source_entity.id = edge.from_entity_id
        LEFT JOIN entities target_entity ON target_entity.id = edge.to_entity_id
        WHERE :projection_id IS NOT NULL
          AND edge.projection_id = :projection_id
          AND projection.project_id = :project_id
          AND {tenant_predicate_sql("projection")}
        """,
        project,
        _projection_node_coverage_params(
            projection_id=projection_id,
            excluded_entity_types=effective_excluded_entity_types(
                session, project_id=project.id, tenant_id=project.tenant_id
            ),
        ),
    )
    return row_dict(row)


__all__ = [
    "network_projection_edge_integrity_payload",
    "network_projection_node_integrity_payload",
    "_node_coverage_fast_path_is_exact",
]
