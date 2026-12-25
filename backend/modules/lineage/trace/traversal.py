"""Depth-limited lineage traversal.

Breadth-first walk of the ``asset_edges`` graph starting from one
asset, used by the lineage query API to build the sidepanel + graph
views. Kept separate from the single-hop service helpers so the
depth-limit and visited-set bookkeeping stay out of ``service.py``'s
hot path.
"""

from __future__ import annotations

import uuid
from collections import deque
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Optional

from sqlmodel import Session

from backend.models.assets.edges import AssetEdge
from backend.modules.assets import AssetKind
from backend.modules.lineage.service import downstream_of, upstream_of


class LineageDirection(StrEnum):
    UPSTREAM = "upstream"
    DOWNSTREAM = "downstream"
    BOTH = "both"


@dataclass
class LineageNode:
    """One asset in the traversal result."""

    kind: AssetKind
    id: uuid.UUID
    depth: int
    """Hops from the origin. ``0`` is the origin itself."""


@dataclass
class LineageResult:
    """Collected traversal output — nodes + every edge walked."""

    origin: LineageNode
    nodes: list[LineageNode] = field(default_factory=list)
    edges: list[AssetEdge] = field(default_factory=list)


def walk_lineage(
    session: Session,
    *,
    asset_kind: AssetKind,
    asset_id: uuid.UUID,
    direction: LineageDirection,
    depth: int,
    tenant_id: Optional[uuid.UUID] = None,
) -> LineageResult:
    """BFS walk of lineage up to ``depth`` hops.

    ``depth`` is the number of edges to traverse; ``depth=0`` returns
    just the origin node with no edges. ``depth=1`` returns the
    origin + every direct neighbor. A traversed cycle short-circuits
    via the visited set, so loops don't cause unbounded recursion.

    ``direction=both`` walks upstream AND downstream from the origin
    (useful for "show me everything that touches this asset"), but
    does NOT zig-zag — a discovered upstream neighbor is only
    explored upstream further.

    Edges whose ``upstream_kind`` or ``downstream_kind`` string can't
    be coerced to :class:`AssetKind` are skipped (e.g., a deprecated
    kind left behind by a migration) — the traversal won't fail the
    request just because of stale lineage rows.

    Performance note: this issues one SELECT per node per layer, so
    cost scales with the breadth of the graph. For sparse lineage
    (the sidepanel case) that's fine. Very wide graphs should
    eventually move to a recursive CTE; the API is a drop-in swap
    when that lands.
    """
    origin = LineageNode(kind=asset_kind, id=asset_id, depth=0)
    result = LineageResult(origin=origin, nodes=[origin])
    if depth <= 0:
        return result

    # Each queue entry is (kind, id, current_depth, edge_direction).
    # edge_direction constrains traversal to prevent bidirectional
    # zig-zag when direction=both.
    visited: set[tuple[str, uuid.UUID]] = {(asset_kind.value, asset_id)}
    seen_edge_ids: set[uuid.UUID] = set()
    queue: deque[tuple[AssetKind, uuid.UUID, int, LineageDirection]] = deque()

    directions_to_explore: list[LineageDirection] = (
        [LineageDirection.UPSTREAM, LineageDirection.DOWNSTREAM]
        if direction is LineageDirection.BOTH
        else [direction]
    )
    for d in directions_to_explore:
        queue.append((asset_kind, asset_id, 0, d))

    while queue:
        current_kind, current_id, current_depth, dir_ = queue.popleft()
        if current_depth >= depth:
            continue
        if dir_ is LineageDirection.UPSTREAM:
            edges = upstream_of(
                session,
                asset_kind=current_kind,
                asset_id=current_id,
                tenant_id=tenant_id,
            )
            next_refs = [(e.upstream_kind, e.upstream_id) for e in edges]
        else:
            edges = downstream_of(
                session,
                asset_kind=current_kind,
                asset_id=current_id,
                tenant_id=tenant_id,
            )
            next_refs = [(e.downstream_kind, e.downstream_id) for e in edges]

        for edge in edges:
            # Dedupe: in direction=both, an edge between two nodes
            # that are each reachable from the origin can surface on
            # both the upstream and downstream pass. The unique edge
            # id is the source of truth either way.
            if edge.id in seen_edge_ids:
                continue
            seen_edge_ids.add(edge.id)
            result.edges.append(edge)

        for kind_str, next_id in next_refs:
            key = (kind_str, next_id)
            if key in visited:
                continue
            visited.add(key)
            try:
                next_kind = AssetKind(kind_str)
            except ValueError:
                # Edge references a deprecated or typo'd kind. Skip
                # the node entirely — we kept the edge in the result
                # because its id is valid, but the caller won't be
                # able to hydrate that neighbor anyway.
                continue
            result.nodes.append(
                LineageNode(
                    kind=next_kind,
                    id=next_id,
                    depth=current_depth + 1,
                )
            )
            queue.append((next_kind, next_id, current_depth + 1, dir_))
    return result
