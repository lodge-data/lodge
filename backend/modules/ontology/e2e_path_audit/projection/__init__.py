"""Projection-side collectors for ontology path audits."""

from __future__ import annotations

from collections.abc import Callable
from time import perf_counter
from typing import Any

from sqlmodel import Session

from backend.core.network.projections import (
    NETWORK_GRAPH_PROJECTION_ENTITY_TYPES,
    NETWORK_GRAPH_PROJECTION_EXCLUDED_ENTITY_TYPE_PREFIXES,
    effective_excluded_entity_types,
    load_network_graph_projection,
    network_graph_signature,
)
from backend.core.network.projections.sql import projection_relationship_signature_state
from backend.models.knowledge.identity_resolution import EntityGraphRevision
from backend.models.projects.projects import Project
from backend.modules.ontology.e2e_path_audit.projection.entity_payload import (
    entity_projection_payload,
)
from backend.modules.ontology.e2e_path_audit.projection.network import (
    network_projection_edge_integrity_payload,
    network_projection_node_coverage_payload,
    network_projection_node_integrity_payload,
)
from backend.modules.ontology.e2e_path_audit.projection.runs import (
    latest_blocked_projection_scope_health,
)
from backend.modules.ontology.e2e_path_audit.projection.semantic import semantic_projection_payload
from backend.modules.ontology.e2e_path_audit.shared import (
    one,
    row_dict,
    rows,
    tenant_predicate_sql,
)
from backend.modules.ontology.tabular_mapping.materialization.freshness import (
    project_active_mapping_materialization_freshness,
)
from backend.modules.ontology.tabular_mapping.sources.health import (
    project_active_mapping_source_health,
)
from backend.modules.ontology.tabular_mapping.sources.quarantine import (
    inactive_mapping_output_health,
)
from backend.modules.ontology.tabular_mapping.sources.recovery import (
    recover_project_tabular_sources,
)


def materialization_payload(
    session: Session,
    project: Project,
    *,
    limit: int,
) -> dict[str, Any]:
    latest_rows = rows(
        session,
        f"""
        WITH latest AS (
            SELECT DISTINCT ON (m.id)
                m.id,
                m.name,
                m.mapping_config->>'entity_type' AS entity_type,
                jsonb_array_length(
                    coalesce(m.mapping_config->'relationship_mappings', '[]')
                ) AS relationship_mappings,
                jsonb_array_length(
                    coalesce(m.mapping_config->'semantic_fact_lifts', '[]')
                ) AS semantic_fact_lifts,
                r.status AS latest_status,
                r.row_count,
                r.entity_count,
                r.relationship_count,
                r.failed_row_count,
                r.completed_at,
                r.started_at
            FROM tabular_ontology_mappings m
            LEFT JOIN tabular_ontology_materialization_runs r ON r.mapping_id = m.id
            WHERE m.project_id = :project_id
              AND {tenant_predicate_sql("m")}
              AND m.status = 'active'
            ORDER BY m.id, r.started_at DESC NULLS LAST
        )
        SELECT *
        FROM latest
        ORDER BY coalesce(row_count, 0) DESC, name ASC
        LIMIT :limit
        """,
        project,
        {"limit": limit},
    )
    status_rows = rows(
        session,
        f"""
        WITH latest AS (
            SELECT DISTINCT ON (m.id)
                m.id,
                r.status,
                r.failed_row_count
            FROM tabular_ontology_mappings m
            LEFT JOIN tabular_ontology_materialization_runs r ON r.mapping_id = m.id
            WHERE m.project_id = :project_id
              AND {tenant_predicate_sql("m")}
              AND m.status = 'active'
            ORDER BY m.id, r.started_at DESC NULLS LAST
        )
        SELECT
            coalesce(status, 'never_run') AS status,
            count(*)::bigint AS mappings,
            sum(coalesce(failed_row_count, 0))::bigint AS failed_rows
        FROM latest
        GROUP BY coalesce(status, 'never_run')
        ORDER BY mappings DESC, status ASC
        """,
        project,
    )
    table_profile = one(
        session,
        f"""
        SELECT
            count(*)::bigint AS active_data_tables,
            sum(row_count)::bigint AS declared_table_rows,
            count(*) FILTER (
                WHERE live_transaction_id IS NOT NULL
            )::bigint AS tables_with_live_transaction
        FROM data_tables d
        WHERE d.project_id = :project_id
          AND {tenant_predicate_sql("d")}
          AND d.archived_at IS NULL
        """,
        project,
    )
    source_health = project_active_mapping_source_health(session, project=project)
    return {
        "data_tables": row_dict(table_profile),
        "latest_mapping_status": [row_dict(row) for row in status_rows],
        "largest_active_mappings": [row_dict(row) for row in latest_rows],
        "source_health": source_health,
        "source_recovery": _source_recovery_payload(
            session,
            project=project,
            source_health=source_health,
            limit=limit,
        ),
        "latest_blocked_projection_scopes": latest_blocked_projection_scope_health(
            session,
            project=project,
            limit=limit,
        ),
        "source_transaction_freshness": (
            project_active_mapping_materialization_freshness(session, project=project)
        ),
        "inactive_mapping_outputs": inactive_mapping_output_health(
            session,
            project=project,
            max_details=limit,
        ),
    }


def _source_recovery_payload(
    session: Session,
    *,
    project: Project,
    source_health: dict[str, Any],
    limit: int,
) -> dict[str, Any]:
    problem_sources = (
        int(source_health.get("degraded_mappings") or 0)
        + int(source_health.get("unreadable_mappings") or 0)
        + int(source_health.get("unknown_mappings") or 0)
    )
    if problem_sources <= 0:
        return {
            "enabled": False,
            "reason": "all active mapping sources are readable",
        }
    recovery = recover_project_tabular_sources(
        session,
        project=project,
        actor_id=None,
        apply=False,
        max_details=limit,
    )
    recoverable = int(recovery.get("recoverable_mappings") or 0)
    scanned = int(recovery.get("active_problem_sources_scanned") or 0)
    return {
        "enabled": True,
        "active_problem_sources_scanned": scanned,
        "recoverable_mappings": recoverable,
        "unrecoverable_mappings": max(scanned - recoverable, 0),
        "recoverable_rows": int(recovery.get("recoverable_rows") or 0),
        "details": recovery.get("details") or [],
        "details_truncated": int(recovery.get("details_truncated") or 0),
        "skipped": recovery.get("skipped") or [],
        "skipped_truncated": int(recovery.get("skipped_truncated") or 0),
    }


def network_projection_payload(
    session: Session,
    project: Project,
    active_revision: EntityGraphRevision | None,
) -> dict[str, Any]:
    stage_timings: dict[str, float] = {}
    projection = _timed(
        stage_timings,
        "load_projection",
        lambda: load_network_graph_projection(
            session,
            project_id=project.id,
            tenant_id=project.tenant_id,
        ),
    )
    current_signature = _timed(
        stage_timings,
        "signature",
        lambda: network_graph_signature(
            session,
            project_id=project.id,
            tenant_id=project.tenant_id,
        ),
    )
    status = "missing"
    if projection is not None:
        status = "fresh" if projection.graph_signature == current_signature else "stale"
    active_revision_id = str(active_revision.id) if active_revision is not None else None
    projection_metadata = projection.metadata_json if projection is not None else {}
    stored_active_revision_id = (
        projection_metadata.get("active_entity_graph_revision_id")
        if isinstance(projection_metadata, dict)
        else None
    )
    source_revision_manifest_id = (
        projection_metadata.get("source_revision_manifest_id")
        if isinstance(projection_metadata, dict)
        else None
    )
    if projection is not None and status == "fresh":
        relationship_count = projection.edge_count
        latest_relationship_updated_at = None
    else:
        relationship_state = _timed(
            stage_timings,
            "relationship_signature_state",
            lambda: projection_relationship_signature_state(
                session,
                project_id=project.id,
                tenant_id=project.tenant_id,
                entity_types=NETWORK_GRAPH_PROJECTION_ENTITY_TYPES,
                excluded_entity_types=effective_excluded_entity_types(
                    session,
                    project_id=project.id,
                    tenant_id=project.tenant_id,
                ),
                excluded_entity_type_prefixes=(
                    NETWORK_GRAPH_PROJECTION_EXCLUDED_ENTITY_TYPE_PREFIXES
                ),
                active_revision_id=active_revision.id if active_revision is not None else None,
                affected_only=False,
            ),
        )
        relationship_count = relationship_state.relationship_count
        latest_relationship_updated_at = relationship_state.latest_relationship_updated_at
    node_coverage = _timed(
        stage_timings,
        "node_coverage",
        lambda: network_projection_node_coverage_payload(
            session,
            project,
            projection_id=projection.id if projection is not None else None,
            limit=25,
        ),
    )
    edge_integrity = _timed(
        stage_timings,
        "edge_integrity",
        lambda: network_projection_edge_integrity_payload(
            session,
            project,
            projection_id=projection.id if projection is not None else None,
            node_coverage=node_coverage,
            projection_node_count=projection.node_count if projection is not None else None,
            projection_edge_count=projection.edge_count if projection is not None else None,
        ),
    )
    node_integrity = _timed(
        stage_timings,
        "node_integrity",
        lambda: network_projection_node_integrity_payload(
            session,
            project,
            projection_id=projection.id if projection is not None else None,
        ),
    )
    return {
        "status": status,
        "current_signature": current_signature,
        "stored_signature": projection.graph_signature if projection else None,
        "projection_id": str(projection.id) if projection else None,
        "active_entity_graph_revision_id": active_revision_id,
        "projection_active_entity_graph_revision_id": stored_active_revision_id,
        "source_revision_manifest_id": source_revision_manifest_id,
        "node_count": projection.node_count if projection else None,
        "edge_count": projection.edge_count if projection else None,
        "community_count": projection.community_count if projection else None,
        "projection_relationship_count": relationship_count,
        "latest_relationship_updated_at": latest_relationship_updated_at,
        "node_coverage": node_coverage,
        "node_integrity": node_integrity,
        "edge_integrity": edge_integrity,
        "stage_timings_sec": stage_timings,
    }


def _timed(
    stage_timings_sec: dict[str, float],
    stage_name: str,
    callback: Callable[[], Any],
) -> Any:
    started_at = perf_counter()
    try:
        return callback()
    finally:
        stage_timings_sec[stage_name] = round(perf_counter() - started_at, 6)


__all__ = [
    "entity_projection_payload",
    "materialization_payload",
    "network_projection_payload",
    "semantic_projection_payload",
]
