"""Trace response serialization helpers."""

from __future__ import annotations

import uuid

from backend.api.asset_lineage.schemas import (
    AssetTraceResponse,
    TraceEdgeOut,
    TraceEvidenceOut,
    TraceLimitsOut,
    TraceNodeOut,
    TraceStatusOut,
)
from backend.modules.assets import AssetKind
from backend.modules.lineage import (
    StalenessStatus,
    TraceNodeState,
    TraceResult,
)

_AI_PROVENANCE_SAFE_KEYS = {
    "origin_class",
    "mark_type",
    "traceability",
    "action",
    "tool_name",
    "turn_index",
    "tool_call_id",
    "state_version",
    "affected_sheets",
    "content_origin_class",
    "content_mark_type",
    "blob_etag",
    "pending_reextract",
    "replacements_count",
}


def trace_response(
    result: TraceResult,
    *,
    names: dict[tuple[AssetKind, uuid.UUID], str],
    visible_conversation_ids: set[uuid.UUID] | None = None,
) -> AssetTraceResponse:
    visible_conversation_ids = visible_conversation_ids or set()
    nodes = [
        TraceNodeOut(
            kind=node.kind,
            id=node.id,
            depth=node.depth,
            project_id=node.project_id,
            accessible=node.accessible,
            state=node.state,
            staleness=node.staleness,
            latest_materialization_id=node.latest_materialization_id,
            latest_materialized_at=node.latest_materialized_at,
            latest_run_id=node.latest_run_id,
            name=names.get((node.kind, node.id)) if node.accessible else None,
        )
        for node in result.nodes
    ]
    edges: list[TraceEdgeOut] = []
    for edge in result.edges:
        ai_provenance = sanitized_ai_provenance(edge.edge_metadata)
        conversation_id = (
            edge.conversation_id
            if edge.conversation_id is not None and edge.conversation_id in visible_conversation_ids
            else None
        )
        evidence = TraceEvidenceOut(
            edge_id=edge.id,
            edge_type=edge.edge_type,
            source_locator=edge.locator,
            target_locator=edge.target_locator,
            emitter_kind=edge.emitter_kind,
            model_id=edge.model_id,
            conversation_id=conversation_id,
            created_by=edge.created_by,
            created_at=edge.created_at,
            ai_provenance=ai_provenance,
            source_snapshot_count=edge.source_snapshot_count,
            latest_source_transaction_id=edge.latest_source_transaction_id,
        )
        edges.append(
            TraceEdgeOut(
                id=edge.id,
                upstream_kind=edge.upstream_kind,
                upstream_id=edge.upstream_id,
                downstream_kind=edge.downstream_kind,
                downstream_id=edge.downstream_id,
                edge_type=edge.edge_type,
                edge_count=1,
                locator=edge.locator,
                target_locator=edge.target_locator,
                emitter_kind=edge.emitter_kind,
                model_id=edge.model_id,
                conversation_id=conversation_id,
                created_by=edge.created_by,
                created_at=edge.created_at,
                ai_provenance=ai_provenance,
                evidence=evidence,
                status_codes=list(edge.status_codes),
            )
        )

    return AssetTraceResponse(
        origin=TraceNodeOut(
            kind=result.origin.kind,
            id=result.origin.id,
            depth=result.origin.depth,
            project_id=result.origin.project_id,
            accessible=result.origin.accessible,
            state=result.origin.state,
            staleness=result.origin.staleness,
            latest_materialization_id=result.origin.latest_materialization_id,
            latest_materialized_at=result.origin.latest_materialized_at,
            latest_run_id=result.origin.latest_run_id,
            name=names.get((result.origin.kind, result.origin.id))
            if result.origin.accessible
            else None,
        ),
        nodes=nodes,
        edges=edges,
        statuses=[
            TraceStatusOut(
                code=status_row.code,
                severity=status_row.severity,
                message=status_row.message,
                node_kind=status_row.node_kind,
                node_id=status_row.node_id,
                edge_id=status_row.edge_id,
            )
            for status_row in result.statuses
        ],
        limits=TraceLimitsOut(
            depth=result.limits.depth,
            max_nodes=result.limits.max_nodes,
            max_ms=result.limits.max_ms,
            elapsed_ms=result.limits.elapsed_ms,
            depth_limit_reached=result.limits.depth_limit_reached,
            node_limit_reached=result.limits.node_limit_reached,
            time_limit_reached=result.limits.time_limit_reached,
        ),
        direction=result.direction,
        locator=result.locator,
    )


def node_out_for_ref(
    *,
    kind: AssetKind,
    asset_id: uuid.UUID,
    depth: int,
    project_id: uuid.UUID | None,
    accessible: bool,
    names: dict[tuple[AssetKind, uuid.UUID], str],
) -> TraceNodeOut:
    if project_id is None:
        state = TraceNodeState.DELETED
    elif not accessible:
        state = TraceNodeState.RESTRICTED
    else:
        state = TraceNodeState.AVAILABLE
    return TraceNodeOut(
        kind=kind,
        id=asset_id,
        depth=depth,
        project_id=project_id if accessible else None,
        accessible=accessible,
        state=state,
        staleness=StalenessStatus.UNKNOWN,
        latest_materialization_id=None,
        latest_materialized_at=None,
        latest_run_id=None,
        name=names.get((kind, asset_id)) if accessible else None,
    )


def sanitized_ai_provenance(metadata: dict | None) -> dict | None:
    if not isinstance(metadata, dict):
        return None
    raw = metadata.get("ai_provenance")
    if not isinstance(raw, dict):
        return None
    out: dict = {}
    for key in _AI_PROVENANCE_SAFE_KEYS:
        value = raw.get(key)
        if isinstance(value, (str, int, float, bool)) or value is None:
            out[key] = value
        elif isinstance(value, list):
            out[key] = [item for item in value if isinstance(item, (str, int, float, bool))][:20]
    return out or None
