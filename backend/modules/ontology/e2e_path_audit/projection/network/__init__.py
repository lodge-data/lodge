"""Network projection node coverage collectors for ontology path audits."""

from __future__ import annotations

from typing import Any

from sqlmodel import Session

from backend.core.network.projections import (
    NETWORK_GRAPH_PROJECTION_ENTITY_TYPES,
    NETWORK_GRAPH_PROJECTION_EXCLUDED_ENTITY_TYPE_PREFIXES,
    effective_excluded_entity_types,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.e2e_path_audit.projection.network.edge_integrity import (
    _node_coverage_fast_path_is_exact,
    network_projection_edge_integrity_payload,
    network_projection_node_integrity_payload,
)
from backend.modules.ontology.e2e_path_audit.projection.network.sql_helpers import (
    _projection_entity_eligible_sql,
    _projection_node_coverage_params,
)
from backend.modules.ontology.e2e_path_audit.shared import (
    row_dict,
    rows,
    tenant_predicate_sql,
)
from backend.modules.ontology.identity_resolution.revisions.revision_sql import (
    effective_revision_membership_cte,
)
from backend.modules.ontology.identity_resolution.revisions.revisions import (
    active_entity_graph_revision_id,
)


def network_projection_node_coverage_payload(
    session: Session,
    project: Project,
    *,
    projection_id: Any | None,
    limit: int,
) -> dict[str, Any]:
    """Report projection node coverage against the current eligibility policy."""

    active_revision_id = active_entity_graph_revision_id(session, project_id=project.id)
    excluded_entity_types = effective_excluded_entity_types(
        session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    params = _projection_node_coverage_params(
        projection_id=projection_id,
        active_revision_id=active_revision_id,
        excluded_entity_types=excluded_entity_types,
    )
    eligible_sql = _projection_entity_eligible_sql("e")
    coverage_rows = [
        row_dict(row)
        for row in rows(
            session,
            f"""
            WITH RECURSIVE
            {effective_revision_membership_cte(include_self_overrides=True)},
            scoped_entities AS MATERIALIZED (
                SELECT
                    e.id,
                    e.entity_type,
                    e.archived_at,
                    membership.member_entity_id IS NOT NULL AS revision_covered,
                    ({eligible_sql}) AS projection_eligible
                FROM entities e
                LEFT JOIN effective_revision_memberships membership
                  ON membership.member_entity_id = e.id
                WHERE e.project_id = :project_id
                  AND {tenant_predicate_sql("e")}
            ),
            active_by_type AS (
                SELECT
                    scoped.entity_type,
                    count(*)::bigint AS active_entities,
                    count(*) FILTER (
                        WHERE scoped.projection_eligible
                    )::bigint AS eligible_entities,
                    count(*) FILTER (
                        WHERE NOT scoped.projection_eligible
                    )::bigint AS excluded_entities
                FROM scoped_entities scoped
                WHERE scoped.archived_at IS NULL
                  AND NOT scoped.revision_covered
                GROUP BY scoped.entity_type
            ),
            projected_by_type AS (
                SELECT
                    scoped.entity_type,
                    count(*)::bigint AS projected_nodes,
                    count(*) FILTER (
                        WHERE scoped.archived_at IS NULL
                          AND NOT scoped.revision_covered
                          AND scoped.projection_eligible
                    )::bigint AS projected_eligible_nodes,
                    count(*) FILTER (
                        WHERE scoped.archived_at IS NOT NULL
                           OR scoped.revision_covered
                           OR NOT scoped.projection_eligible
                    )::bigint AS projected_excluded_nodes
                FROM network_graph_projection_nodes node
                JOIN scoped_entities scoped ON scoped.id = node.entity_id
                WHERE :projection_id IS NOT NULL
                  AND node.projection_id = :projection_id
                GROUP BY scoped.entity_type
            ),
            coverage AS (
                SELECT
                    coalesce(active_by_type.entity_type, projected_by_type.entity_type)
                        AS entity_type,
                    coalesce(active_by_type.active_entities, 0)::bigint AS active_entities,
                    coalesce(active_by_type.eligible_entities, 0)::bigint AS eligible_entities,
                    coalesce(active_by_type.excluded_entities, 0)::bigint AS excluded_entities,
                    coalesce(projected_by_type.projected_nodes, 0)::bigint AS projected_nodes,
                    coalesce(projected_by_type.projected_eligible_nodes, 0)::bigint
                        AS projected_eligible_nodes,
                    coalesce(projected_by_type.projected_excluded_nodes, 0)::bigint
                        AS projected_excluded_nodes
                FROM active_by_type
                FULL OUTER JOIN projected_by_type
                  ON projected_by_type.entity_type = active_by_type.entity_type
            )
            SELECT
                entity_type,
                active_entities,
                eligible_entities,
                excluded_entities,
                projected_nodes,
                projected_eligible_nodes,
                projected_excluded_nodes,
                greatest(eligible_entities - projected_eligible_nodes, 0)::bigint
                    AS missing_eligible_nodes
            FROM coverage
            ORDER BY
                greatest(eligible_entities - projected_eligible_nodes, 0) DESC,
                projected_excluded_nodes DESC,
                excluded_entities DESC,
                active_entities DESC,
                entity_type ASC
            """,
            project,
            params,
        )
    ]
    totals = _node_coverage_totals(coverage_rows)
    return {
        "policy": {
            "entity_type_allowlist": list(NETWORK_GRAPH_PROJECTION_ENTITY_TYPES),
            "excluded_entity_types": sorted(excluded_entity_types),
            "excluded_entity_type_prefixes": list(
                NETWORK_GRAPH_PROJECTION_EXCLUDED_ENTITY_TYPE_PREFIXES
            ),
        },
        "totals": totals,
        "by_type": coverage_rows[:limit],
    }


def _node_coverage_totals(coverage_rows: list[dict[str, Any]]) -> dict[str, int]:
    totals = {
        "active_entities": sum(int(row.get("active_entities") or 0) for row in coverage_rows),
        "eligible_entities": sum(int(row.get("eligible_entities") or 0) for row in coverage_rows),
        "excluded_entities": sum(int(row.get("excluded_entities") or 0) for row in coverage_rows),
        "projected_nodes": sum(int(row.get("projected_nodes") or 0) for row in coverage_rows),
        "projected_eligible_nodes": sum(
            int(row.get("projected_eligible_nodes") or 0) for row in coverage_rows
        ),
        "projected_excluded_nodes": sum(
            int(row.get("projected_excluded_nodes") or 0) for row in coverage_rows
        ),
    }
    totals["missing_eligible_nodes"] = max(
        totals["eligible_entities"] - totals["projected_eligible_nodes"],
        0,
    )
    return totals


__all__ = [
    "network_projection_edge_integrity_payload",
    "network_projection_node_integrity_payload",
    "network_projection_node_coverage_payload",
    "_node_coverage_fast_path_is_exact",
]
