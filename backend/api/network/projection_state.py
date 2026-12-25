"""Projection state helpers for network API routes."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import bindparam, text
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlmodel import Session

from backend.core.network.projections import (
    NETWORK_GRAPH_LAYOUT_ALGORITHM,
    center_window_meta,
    load_network_graph_projection,
    projection_meta,
)
from backend.core.network.projections.gated_counts import gated_projection_counts
from backend.core.network.projections.inputs_watermark import projection_inputs_as_of
from backend.core.ontology.branch_scope import current_project_branch_id
from backend.core.ontology.branch_visibility import branch_owned_sql, main_owned_sql
from backend.models.assets.graph_executions import AssetGraphExecution
from backend.models.workspaces.network_graph_projections import NetworkGraphProjection
from backend.modules.asset_graph.assets.network_graph_projection import (
    enqueue_network_projection_recompute as _enqueue_projection_recompute,
)
from backend.modules.asset_graph.assets.network_graph_projection import (
    latest_network_projection_execution as _latest_projection_execution,
)
from backend.modules.ontology.active_revision_access import (
    active_entity_graph_revision_id,
)


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _execution_meta(
    row: AssetGraphExecution | None,
    *,
    include_error: bool,
) -> dict | None:
    if row is None:
        return None
    payload = {
        "id": str(row.id),
        "asset_key": row.asset_key,
        "partition_key": row.partition_key,
        "status": row.status,
        "attempts": row.attempts,
        "max_attempts": row.max_attempts,
        "source": row.source,
        "last_started_at": _iso(row.last_started_at),
        "last_finished_at": _iso(row.last_finished_at),
        "next_attempt_at": _iso(row.next_attempt_at),
        "dead_lettered_at": _iso(row.dead_lettered_at),
        "updated_at": row.updated_at.isoformat(),
    }
    if include_error:
        payload["last_error"] = row.last_error
    return payload


def _projection_status(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    validate_freshness: bool = True,
) -> tuple[NetworkGraphProjection | None, str, str]:
    projection = load_network_graph_projection(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
    )
    if projection is None:
        return projection, "missing", ""
    if not validate_freshness:
        if projection.layout_algorithm != NETWORK_GRAPH_LAYOUT_ALGORITHM:
            return projection, "stale", projection.graph_signature
        active_revision_id = active_entity_graph_revision_id(session, project_id=project_id)
        active_revision_token = str(active_revision_id) if active_revision_id is not None else None
        if (projection.metadata_json or {}).get(
            "active_entity_graph_revision_id"
        ) != active_revision_token:
            return projection, "stale", projection.graph_signature
        return projection, "fresh", projection.graph_signature
    if _projection_has_fresh_inputs(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
        projection=projection,
    ):
        return projection, "fresh", projection.graph_signature
    return projection, "stale", projection.graph_signature


def _projection_has_fresh_inputs(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    projection: NetworkGraphProjection,
) -> bool:
    if projection.layout_algorithm != NETWORK_GRAPH_LAYOUT_ALGORITHM:
        return False
    active_revision_id = active_entity_graph_revision_id(session, project_id=project_id)
    active_revision_token = str(active_revision_id) if active_revision_id is not None else None
    if (projection.metadata_json or {}).get(
        "active_entity_graph_revision_id"
    ) != active_revision_token:
        return False
    from backend.core.network.projections.signature import network_graph_signature
    from backend.modules.permissions.data_access.caller_dependence import (
        caller_dependence_select,
    )

    # The project-wide probe, not the graph-only one: the timestamp scan below
    # runs under the caller's row security, so a restricted mapping, document or
    # table update it cannot see would leave the projection reported fresh.
    caller_dependent = any(
        session.execute(
            text(f"SELECT {caller_dependence_select()}"), {"project_id": project_id}
        ).one()
    )
    if caller_dependent:
        return projection.graph_signature == network_graph_signature(
            session, project_id=project_id, tenant_id=tenant_id
        )
    # Not ``projection.updated_at``: placement passes and cached map windows
    # rewrite the row, which would hide every change made before them.
    inputs_as_of = projection_inputs_as_of(projection.metadata_json)
    if inputs_as_of is None:
        return False
    row = session.execute(
        _projection_inputs_changed_since_sql(),
        {
            "project_id": project_id,
            "tenant_id": tenant_id,
            "inputs_as_of": inputs_as_of,
            "branch_id": current_project_branch_id(),
        },
    ).one()
    return not bool(row[0])


def _main_or_branch_sql(table: str) -> str:
    main = main_owned_sql(None, table=table)
    return f"({main} OR {branch_owned_sql(None, param='branch_id', table=table)})"


def _projection_inputs_changed_since_sql():
    return text(
        f"""
        SELECT
            EXISTS (
                SELECT 1
                FROM entities
                WHERE project_id = :project_id
                  AND archived_at IS NULL
                  AND updated_at > :inputs_as_of
                  AND ((:tenant_id IS NULL AND tenant_id IS NULL) OR tenant_id = :tenant_id)
                LIMIT 1
            )
            OR EXISTS (
                SELECT 1
                FROM entity_relationships
                WHERE project_id = :project_id
                  AND updated_at > :inputs_as_of
                  AND ((:tenant_id IS NULL AND tenant_id IS NULL) OR tenant_id = :tenant_id)
                LIMIT 1
            )
            OR EXISTS (
                SELECT 1
                FROM tabular_relationship_bundles
                WHERE project_id = :project_id
                  AND ((:tenant_id IS NULL AND tenant_id IS NULL) OR tenant_id = :tenant_id)
                  AND updated_at > :inputs_as_of
                  AND {_main_or_branch_sql("tabular_relationship_bundles")}
                LIMIT 1
            )
            OR EXISTS (
                SELECT 1
                FROM tabular_ontology_mappings
                WHERE project_id = :project_id
                  AND ((:tenant_id IS NULL AND tenant_id IS NULL) OR tenant_id = :tenant_id)
                  AND updated_at > :inputs_as_of
                  AND {_main_or_branch_sql("tabular_ontology_mappings")}
                LIMIT 1
            )
            OR EXISTS (
                SELECT 1
                FROM ontology_entity_contributions
                WHERE project_id = :project_id
                  AND updated_at > :inputs_as_of
                  AND ((:tenant_id IS NULL AND tenant_id IS NULL) OR tenant_id = :tenant_id)
                LIMIT 1
            )
            OR EXISTS (
                SELECT 1
                FROM entity_document_contributions
                WHERE project_id = :project_id
                  AND updated_at > :inputs_as_of
                  AND ((:tenant_id IS NULL AND tenant_id IS NULL) OR tenant_id = :tenant_id)
                LIMIT 1
            )
            OR EXISTS (
                SELECT 1
                FROM ontology_relationship_contributions
                WHERE project_id = :project_id
                  AND updated_at > :inputs_as_of
                  AND ((:tenant_id IS NULL AND tenant_id IS NULL) OR tenant_id = :tenant_id)
                LIMIT 1
            )
            OR EXISTS (
                SELECT 1
                FROM tabular_relationship_assertions compact
                JOIN entity_tabular_contributions source_row
                  ON source_row.id = compact.entity_tabular_contribution_id
                WHERE source_row.project_id = :project_id
                  AND source_row.updated_at > :inputs_as_of
                  AND ((:tenant_id IS NULL AND source_row.tenant_id IS NULL)
                       OR source_row.tenant_id = :tenant_id)
                LIMIT 1
            )
            OR EXISTS (
                SELECT 1
                FROM ontology_schemas
                WHERE project_id = :project_id
                  AND updated_at > :inputs_as_of
                  AND ((:tenant_id IS NULL AND tenant_id IS NULL) OR tenant_id = :tenant_id)
                LIMIT 1
            )
            OR EXISTS (
                SELECT 1
                FROM entity_identifier_claims
                WHERE project_id = :project_id
                  AND updated_at > :inputs_as_of
                  AND ((:tenant_id IS NULL AND tenant_id IS NULL) OR tenant_id = :tenant_id)
                LIMIT 1
            )
            OR EXISTS (
                SELECT 1
                FROM entity_resolution_contracts
                WHERE project_id = :project_id
                  AND updated_at > :inputs_as_of
                  AND ((:tenant_id IS NULL AND tenant_id IS NULL) OR tenant_id = :tenant_id)
                LIMIT 1
            )
            OR EXISTS (
                SELECT 1
                FROM entity_resolution_decisions
                WHERE project_id = :project_id
                  AND updated_at > :inputs_as_of
                  AND ((:tenant_id IS NULL AND tenant_id IS NULL) OR tenant_id = :tenant_id)
                LIMIT 1
            ) AS inputs_changed
        """
    ).bindparams(
        bindparam("project_id", type_=PG_UUID(as_uuid=True)),
        bindparam("tenant_id", type_=PG_UUID(as_uuid=True)),
        bindparam("branch_id", type_=PG_UUID(as_uuid=True)),
    )


def _network_projection_meta(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    projection: NetworkGraphProjection | None,
    status: str,
    current_signature: str | None,
    can_recompute: bool,
    execution: AssetGraphExecution | None = None,
) -> dict:
    payload = projection_meta(
        projection,
        status=status,
        current_signature=current_signature,
    )
    active_revision_id = active_entity_graph_revision_id(session, project_id=project_id)
    if active_revision_id is not None:
        payload["active_entity_graph_revision_id"] = str(active_revision_id)
    payload["can_recompute"] = can_recompute
    if status in {"missing", "stale", "unsupported_filter"}:
        payload["stale_blocked_reason"] = _projection_blocked_reason(status)
    execution_row = execution
    if execution_row is None and status != "fresh":
        execution_row = _latest_projection_execution(
            session,
            project_id=project_id,
            tenant_id=tenant_id,
        )
    if execution_row is not None:
        payload["queued_recompute"] = execution_row.status in {"queued", "pending", "running"}
        payload["execution"] = _execution_meta(
            execution_row,
            include_error=can_recompute,
        )
    return payload


def _projection_blocked_reason(status: str) -> str:
    if status == "missing":
        return "network graph projection is missing; recompute is required before rendering"
    if status == "stale":
        return "network graph projection is stale for the active ontology revision"
    if status == "unsupported_filter":
        return "project-scale network views render projection windows, not live CPU-filtered graphs"
    return "network graph projection is not fresh"


def _blocked_graph_response(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    projection: NetworkGraphProjection | None,
    status: str,
    current_signature: str | None,
    can_recompute: bool,
    execution: AssetGraphExecution | None,
    max_nodes: int,
    max_edges: int,
    center_entity_ids: list[uuid.UUID],
    hops: int,
    include_totals: bool = True,
) -> dict:
    graph_window = {
        "mode": "projection_blocked",
        "max_nodes": max_nodes,
        "max_edges": max_edges,
        "has_more_nodes": False,
        "has_more_edges": False,
    }
    if center_entity_ids:
        graph_window.update(center_window_meta(center_entity_ids))
        graph_window["hops"] = hops
    blocked_counts = gated_projection_counts(session, projection) if include_totals else None
    return {
        "nodes": [],
        "edges": [],
        "meta": {
            # Gated, not zeroed. This response carries no rows, so the totals are
            # all the caller gets, which is why they are the caller's own.
            **(
                {
                    "total_entities": blocked_counts.entities,
                    "total_relationships": blocked_counts.relationships,
                    "communities_detected": blocked_counts.communities,
                }
                if blocked_counts is not None
                else {}
            ),
            "returned_nodes": 0,
            "returned_edges": 0,
            "type_counts": {},
            "relationship_type_counts": {},
            "graph_window": graph_window,
            "graph_projection": _network_projection_meta(
                session,
                project_id=project_id,
                tenant_id=tenant_id,
                projection=projection,
                status=status,
                current_signature=current_signature,
                can_recompute=can_recompute,
                execution=execution,
            ),
        },
    }


__all__ = [
    "_blocked_graph_response",
    "_enqueue_projection_recompute",
    "_latest_projection_execution",
    "_network_projection_meta",
    "_projection_has_fresh_inputs",
    "_projection_status",
]
