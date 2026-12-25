"""Trace and impact analysis over recorded asset lineage.

The older ``walk_lineage`` helper answers "what nodes are nearby?".
This module answers "what evidence do we have, and where does the
evidence stop being complete?"  It keeps traversal bounded by depth,
node count, and wall-clock time, then annotates every segment with
access, deletion, staleness, and locator evidence so UI and agents can
distinguish recorded facts from partial paths.
"""

from __future__ import annotations

import time
import uuid
from typing import Any, Optional

import sqlalchemy as sa
from sqlmodel import Session, col, select

from backend.core.auth.base import AuthUser
from backend.models.assets.edges import AssetEdge, AssetEdgeSnapshot
from backend.models.assets.materializations import AssetMaterialization
from backend.modules.assets import AssetKind
from backend.modules.lineage.access import (
    accessible_project_ids,
    load_project_ids,
    visible_asset_refs,
)
from backend.modules.lineage.service import downstream_of, upstream_of
from backend.modules.lineage.snapshots import edge_snapshots
from backend.modules.lineage.staleness import StalenessStatus, compute_staleness
from backend.modules.lineage.trace.traversal import LineageDirection
from backend.modules.lineage.trace.types import (
    RawTraceNode,
    TraceEdge,
    TraceLimitFlags,
    TraceLimits,
    TraceLocatorRole,
    TraceNode,
    TraceNodeState,
    TraceResult,
    TraceSeverity,
    TraceStatus,
    TraceStatusCode,
)


def trace_asset(
    session: Session,
    *,
    asset_kind: AssetKind,
    asset_id: uuid.UUID,
    direction: LineageDirection,
    depth: int,
    tenant_id: Optional[uuid.UUID],
    user: AuthUser,
    origin_project_id: uuid.UUID,
    max_nodes: int = 100,
    max_ms: int = 1000,
    locator: dict[str, Any] | None = None,
    locator_role: TraceLocatorRole = TraceLocatorRole.AUTO,
) -> TraceResult:
    """Return a bounded, evidence-bearing lineage trace.

    ``locator`` filters only the first hop from the origin. Upstream
    traces match the origin-side target locator by default ("why did
    this value get written?"); downstream impact traces match the
    source locator by default ("what used this value?").
    """

    started = time.monotonic()
    deadline = started + (max_ms / 1000)
    max_nodes = max(1, max_nodes)
    depth = max(0, depth)

    raw_nodes: dict[tuple[AssetKind, uuid.UUID], RawTraceNode] = {
        (asset_kind, asset_id): RawTraceNode(asset_kind, asset_id, 0)
    }
    raw_edges: dict[uuid.UUID, AssetEdge] = {}
    statuses: list[TraceStatus] = []
    status_keys: set[tuple[Any, ...]] = set()
    flags = TraceLimitFlags()
    depth_frontier: set[tuple[AssetKind, uuid.UUID, LineageDirection]] = set()

    def add_status(
        code: TraceStatusCode,
        severity: TraceSeverity,
        message: str,
        *,
        node_kind: AssetKind | None = None,
        node_id: uuid.UUID | None = None,
        edge_id: uuid.UUID | None = None,
    ) -> None:
        key = (code, node_kind, node_id, edge_id)
        if key in status_keys:
            return
        status_keys.add(key)
        statuses.append(
            TraceStatus(
                code=code,
                severity=severity,
                message=message,
                node_kind=node_kind,
                node_id=node_id,
                edge_id=edge_id,
            )
        )

    directions_to_explore: list[LineageDirection] = (
        [LineageDirection.UPSTREAM, LineageDirection.DOWNSTREAM]
        if direction == LineageDirection.BOTH
        else [direction]
    )
    queue: list[tuple[AssetKind, uuid.UUID, int, LineageDirection]] = [
        (asset_kind, asset_id, 0, d) for d in directions_to_explore
    ]
    if depth == 0:
        depth_frontier.update((asset_kind, asset_id, d) for d in directions_to_explore)
    head = 0

    while head < len(queue):
        if time.monotonic() > deadline:
            flags.time_limit_reached = True
            add_status(
                TraceStatusCode.TIME_LIMIT,
                "warning",
                "Trace stopped at the configured time bound.",
            )
            break

        current_kind, current_id, current_depth, dir_ = queue[head]
        head += 1
        if current_depth >= depth:
            continue

        edges = (
            upstream_of(
                session,
                asset_kind=current_kind,
                asset_id=current_id,
                tenant_id=tenant_id,
            )
            if dir_ == LineageDirection.UPSTREAM
            else downstream_of(
                session,
                asset_kind=current_kind,
                asset_id=current_id,
                tenant_id=tenant_id,
            )
        )
        pinned = (
            _snapshot_pins(session, edges)
            if current_depth == 0 and locator is not None and "transaction_id" in locator
            else {}
        )

        for edge in edges:
            if time.monotonic() > deadline:
                flags.time_limit_reached = True
                add_status(
                    TraceStatusCode.TIME_LIMIT,
                    "warning",
                    "Trace stopped at the configured time bound.",
                )
                break

            if (
                current_depth == 0
                and locator is not None
                and not _edge_matches_origin_locator(
                    edge, dir_, locator, locator_role, pinned.get(edge.id, frozenset())
                )
            ):
                continue

            if current_depth == 0 and dir_ == LineageDirection.UPSTREAM:
                flags.matched_first_hop_upstream = True

            try:
                next_kind = AssetKind(
                    edge.upstream_kind
                    if dir_ == LineageDirection.UPSTREAM
                    else edge.downstream_kind
                )
            except ValueError:
                add_status(
                    TraceStatusCode.DELETED_SEGMENT,
                    "warning",
                    "Trace edge references a deprecated or unknown asset kind.",
                    edge_id=edge.id,
                )
                continue

            next_id = edge.upstream_id if dir_ == LineageDirection.UPSTREAM else edge.downstream_id
            next_key = (next_kind, next_id)
            next_depth = current_depth + 1

            existing = raw_nodes.get(next_key)
            if existing is not None:
                raw_edges.setdefault(edge.id, edge)
                if next_depth > existing.depth:
                    flags.cycle_detected = True
                    add_status(
                        TraceStatusCode.CYCLE,
                        "info",
                        "Trace encountered a previously visited node and bounded the cycle.",
                        node_kind=next_kind,
                        node_id=next_id,
                        edge_id=edge.id,
                    )
                continue

            if len(raw_nodes) >= max_nodes:
                flags.node_limit_reached = True
                add_status(
                    TraceStatusCode.NODE_LIMIT,
                    "warning",
                    "Trace stopped at the configured node-count bound.",
                    edge_id=edge.id,
                )
                continue

            raw_edges.setdefault(edge.id, edge)
            raw_nodes[next_key] = RawTraceNode(next_kind, next_id, next_depth)
            if next_depth >= depth:
                depth_frontier.add((next_kind, next_id, dir_))
            else:
                queue.append((next_kind, next_id, next_depth, dir_))

    for frontier_kind, frontier_id, frontier_direction in depth_frontier:
        edges = (
            upstream_of(
                session,
                asset_kind=frontier_kind,
                asset_id=frontier_id,
                tenant_id=tenant_id,
            )
            if frontier_direction == LineageDirection.UPSTREAM
            else downstream_of(
                session,
                asset_kind=frontier_kind,
                asset_id=frontier_id,
                tenant_id=tenant_id,
            )
        )
        if edges:
            flags.depth_limit_reached = True
            break

    if locator is not None and direction in (LineageDirection.UPSTREAM, LineageDirection.BOTH):
        if not flags.matched_first_hop_upstream:
            add_status(
                TraceStatusCode.MISSING_PRODUCER,
                "warning",
                "No recorded producer edge matched the requested value locator.",
                node_kind=asset_kind,
                node_id=asset_id,
            )

    refs = list(raw_nodes.keys())
    project_map = load_project_ids(session, refs)
    other_project_ids = {
        pid for pid in project_map.values() if pid is not None and pid != origin_project_id
    }
    visible_project_ids = accessible_project_ids(session, other_project_ids, user)
    visible_project_ids.add(origin_project_id)
    visible_refs = visible_asset_refs(
        session,
        refs=refs,
        project_map=project_map,
        visible_project_ids=visible_project_ids,
        user=user,
    )
    hidden_within_visible_projects = {
        ref
        for ref in refs
        if project_map.get(ref) in visible_project_ids and ref not in visible_refs
    }

    staleness = compute_staleness(
        session,
        [(kind.value, node_id) for kind, node_id in refs],
        tenant_id=tenant_id,
    )
    latest = _load_latest_materializations(session, refs, tenant_id=tenant_id)

    nodes_by_key: dict[tuple[AssetKind, uuid.UUID], TraceNode] = {}
    for key, raw in raw_nodes.items():
        if key in hidden_within_visible_projects:
            continue
        pid = project_map.get(key)
        if pid is None:
            state = TraceNodeState.DELETED
            accessible = False
            add_status(
                TraceStatusCode.DELETED_SEGMENT,
                "warning",
                "Trace references an asset row that no longer exists.",
                node_kind=raw.kind,
                node_id=raw.id,
            )
            if raw.depth > 0:
                add_status(
                    TraceStatusCode.MISSING_PRODUCER,
                    "warning",
                    "A recorded producer segment is missing its asset row.",
                    node_kind=raw.kind,
                    node_id=raw.id,
                )
        elif key not in visible_refs:
            state = TraceNodeState.RESTRICTED
            accessible = False
            add_status(
                TraceStatusCode.UNAUTHORIZED_SEGMENT,
                "warning",
                "Trace includes a segment in a project the caller cannot access.",
                node_kind=raw.kind,
                node_id=raw.id,
            )
        else:
            state = TraceNodeState.AVAILABLE
            accessible = True

        node_staleness = staleness.get((raw.kind.value, raw.id), StalenessStatus.UNKNOWN)
        if node_staleness == StalenessStatus.STALE:
            add_status(
                TraceStatusCode.STALE_SEGMENT,
                "warning",
                "Trace includes a segment whose upstream materialized more recently.",
                node_kind=raw.kind,
                node_id=raw.id,
            )

        materialization = latest.get(key)
        nodes_by_key[key] = TraceNode(
            kind=raw.kind,
            id=raw.id,
            depth=raw.depth,
            project_id=pid if accessible else None,
            accessible=accessible,
            state=state,
            staleness=node_staleness,
            latest_materialization_id=materialization.id if materialization else None,
            latest_materialized_at=materialization.emitted_at if materialization else None,
            latest_run_id=materialization.run_id if materialization else None,
        )

    edge_out: list[TraceEdge] = []
    snapshots = edge_snapshots(session, raw_edges.keys())
    for edge in raw_edges.values():
        try:
            upstream_kind = AssetKind(edge.upstream_kind)
            downstream_kind = AssetKind(edge.downstream_kind)
        except ValueError:
            continue
        if (upstream_kind, edge.upstream_id) not in nodes_by_key or (
            downstream_kind,
            edge.downstream_id,
        ) not in nodes_by_key:
            continue
        status_codes: list[TraceStatusCode] = []
        for endpoint in (
            nodes_by_key.get((upstream_kind, edge.upstream_id)),
            nodes_by_key.get((downstream_kind, edge.downstream_id)),
        ):
            if endpoint is None:
                continue
            if endpoint.state == TraceNodeState.RESTRICTED:
                status_codes.append(TraceStatusCode.UNAUTHORIZED_SEGMENT)
            if endpoint.state == TraceNodeState.DELETED:
                status_codes.append(TraceStatusCode.DELETED_SEGMENT)
            if endpoint.staleness == StalenessStatus.STALE:
                status_codes.append(TraceStatusCode.STALE_SEGMENT)

        target_locator = _edge_target_locator(edge)
        pins = snapshots.get(edge.id)
        edge_out.append(
            TraceEdge(
                id=edge.id,
                upstream_kind=upstream_kind,
                upstream_id=edge.upstream_id,
                downstream_kind=downstream_kind,
                downstream_id=edge.downstream_id,
                edge_type=edge.edge_type,
                locator=edge.locator,
                target_locator=target_locator,
                emitter_kind=edge.emitter_kind,
                model_id=edge.model_id,
                conversation_id=edge.conversation_id,
                created_by=edge.created_by,
                created_at=edge.created_at,
                edge_metadata=edge.edge_metadata,
                status_codes=tuple(dict.fromkeys(status_codes)),
                source_snapshot_count=pins.count if pins else 0,
                latest_source_transaction_id=pins.latest_transaction_id if pins else None,
            )
        )

    partial_codes = {
        TraceStatusCode.MISSING_PRODUCER,
        TraceStatusCode.UNAUTHORIZED_SEGMENT,
        TraceStatusCode.DELETED_SEGMENT,
        TraceStatusCode.DEPTH_LIMIT,
        TraceStatusCode.NODE_LIMIT,
        TraceStatusCode.TIME_LIMIT,
    }
    if flags.depth_limit_reached:
        add_status(
            TraceStatusCode.DEPTH_LIMIT,
            "info",
            "Trace reached the configured depth bound; deeper dependencies may exist.",
        )
    if any(s.code in partial_codes for s in statuses):
        leading_status = TraceStatus(
            code=TraceStatusCode.PARTIAL_PATH,
            severity="warning",
            message=(
                "Trace is partial because at least one segment is bounded, "
                "missing, or unauthorized."
            ),
        )
    else:
        leading_status = TraceStatus(
            code=TraceStatusCode.COMPLETE_PATH,
            severity="info",
            message="Trace completed within the requested bounds.",
        )

    elapsed_ms = int((time.monotonic() - started) * 1000)
    sorted_nodes = sorted(nodes_by_key.values(), key=lambda n: (n.depth, n.kind.value, str(n.id)))
    sorted_edges = sorted(edge_out, key=lambda e: e.created_at)
    hidden_kind_ids = {(kind.value, node_id) for kind, node_id in hidden_within_visible_projects}
    hidden_edge_ids = {
        edge.id
        for edge in raw_edges.values()
        if (edge.upstream_kind, edge.upstream_id) in hidden_kind_ids
        or (edge.downstream_kind, edge.downstream_id) in hidden_kind_ids
    }
    visible_statuses = [
        row
        for row in statuses
        if (row.node_kind, row.node_id) not in hidden_within_visible_projects
        and row.edge_id not in hidden_edge_ids
    ]
    if any(row.code in partial_codes for row in visible_statuses):
        leading_status = TraceStatus(
            code=TraceStatusCode.PARTIAL_PATH,
            severity="warning",
            message=(
                "Trace is partial because at least one segment is bounded, "
                "missing, or unauthorized."
            ),
        )
    else:
        leading_status = TraceStatus(
            code=TraceStatusCode.COMPLETE_PATH,
            severity="info",
            message="Trace completed within the requested bounds.",
        )
    return TraceResult(
        origin=nodes_by_key[(asset_kind, asset_id)],
        nodes=sorted_nodes,
        edges=sorted_edges,
        statuses=[leading_status, *visible_statuses],
        limits=TraceLimits(
            depth=depth,
            max_nodes=max_nodes,
            max_ms=max_ms,
            elapsed_ms=elapsed_ms,
            depth_limit_reached=flags.depth_limit_reached,
            node_limit_reached=flags.node_limit_reached,
            time_limit_reached=flags.time_limit_reached,
        ),
        direction=direction,
        locator=locator,
    )


def _snapshot_pins(session: Session, edges: list[AssetEdge]) -> dict[uuid.UUID, frozenset[str]]:
    """The source snapshots pinned on each of ``edges``, in one read."""

    if not edges:
        return {}
    pins: dict[uuid.UUID, set[str]] = {}
    for edge_id, transaction_id in session.execute(
        select(col(AssetEdgeSnapshot.edge_id), col(AssetEdgeSnapshot.transaction_id)).where(
            col(AssetEdgeSnapshot.edge_id).in_([edge.id for edge in edges])
        )
    ):
        pins.setdefault(edge_id, set()).add(str(transaction_id))
    return {edge_id: frozenset(values) for edge_id, values in pins.items()}


def _edge_matches_origin_locator(
    edge: AssetEdge,
    direction: LineageDirection,
    locator: dict[str, Any],
    locator_role: TraceLocatorRole,
    pinned_transactions: frozenset[str] = frozenset(),
) -> bool:
    target_locator = _edge_target_locator(edge)
    if locator_role == TraceLocatorRole.AUTO:
        role = (
            TraceLocatorRole.TARGET
            if direction == LineageDirection.UPSTREAM
            else TraceLocatorRole.SOURCE
        )
    else:
        role = locator_role

    if role in (TraceLocatorRole.SOURCE, TraceLocatorRole.EITHER):
        if _locator_contains(edge.locator, locator):
            return True
        # A row edge carries its source snapshots as pins, not in its locator.
        if (
            edge.locator is not None
            and "transaction_id" not in edge.locator
            and str(locator.get("transaction_id")) in pinned_transactions
            and _locator_contains(
                edge.locator,
                {key: value for key, value in locator.items() if key != "transaction_id"},
            )
        ):
            return True
    if role in (TraceLocatorRole.TARGET, TraceLocatorRole.EITHER):
        if _locator_contains(target_locator, locator):
            return True
    return False


def _edge_target_locator(edge: AssetEdge) -> dict[str, Any] | None:
    metadata = edge.edge_metadata or {}
    target_locator = metadata.get("target_locator")
    if isinstance(target_locator, dict):
        return target_locator
    return edge.downstream_locator


def _locator_contains(candidate: dict[str, Any] | None, expected: dict[str, Any]) -> bool:
    if not candidate:
        return False
    return all(candidate.get(key) == value for key, value in expected.items())


def _load_latest_materializations(
    session: Session,
    refs: list[tuple[AssetKind, uuid.UUID]],
    *,
    tenant_id: Optional[uuid.UUID],
) -> dict[tuple[AssetKind, uuid.UUID], AssetMaterialization]:
    if not refs:
        return {}
    ref_values = [(kind.value, asset_id) for kind, asset_id in refs]
    stmt = (
        select(AssetMaterialization)
        .where(
            sa.tuple_(
                col(AssetMaterialization.asset_kind),
                col(AssetMaterialization.asset_id),
            ).in_(ref_values)
        )
        .order_by(
            col(AssetMaterialization.emitted_at).desc(),
            col(AssetMaterialization.id).desc(),
        )
    )
    if tenant_id is None:
        stmt = stmt.where(col(AssetMaterialization.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(AssetMaterialization.tenant_id) == tenant_id)

    out: dict[tuple[AssetKind, uuid.UUID], AssetMaterialization] = {}
    for row in session.scalars(stmt).all():
        try:
            key = (AssetKind(row.asset_kind), row.asset_id)
        except ValueError:
            continue
        out.setdefault(key, row)
    return out
