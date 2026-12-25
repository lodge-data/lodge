"""Projection-backed bounded breadth-first traversal."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Literal

from sqlmodel import Session, col, select

from backend.core.agent.agent_disclosure import agent_hidden_ids
from backend.models.workspaces.network_graph_projections import (
    NetworkGraphProjection,
    NetworkGraphProjectionEdge,
    NetworkGraphProjectionNode,
)
from backend.modules.assets.types import AssetKind

TraversalDirection = Literal["outbound", "inbound", "both"]

MAX_EDGE_PROBE_PER_LAYER = 50_000
MIN_EDGE_PROBE_PER_LAYER = 1_000
EDGE_PROBE_PER_NODE = 20


@dataclass(frozen=True)
class TraversalRequest:
    start_entity_ids: tuple[uuid.UUID, ...]
    target_entity_ids: tuple[uuid.UUID, ...]
    relationship_types: tuple[str, ...]
    direction: TraversalDirection
    max_hops: int
    max_nodes: int


@dataclass(frozen=True)
class TraversalResult:
    parents: dict[
        uuid.UUID,
        tuple[uuid.UUID | None, NetworkGraphProjectionEdge | None],
    ]
    depths: dict[uuid.UUID, int]
    node_ranks: dict[uuid.UUID, int]
    missing_start_ids: tuple[uuid.UUID, ...]
    missing_target_ids: tuple[uuid.UUID, ...]
    node_limit_reached: bool
    edge_probe_truncated: bool
    hop_limit_reached: bool


def traverse_projection(
    session: Session,
    *,
    project_id: uuid.UUID,
    projection: NetworkGraphProjection,
    request: TraversalRequest,
) -> TraversalResult:
    """Return one bounded shortest-path tree rooted at the requested starts.

    Only entities and relationships the agent may disclose take part: a
    withheld start or target reads as missing from the projection, and no path
    runs through a withheld entity or relationship. Each hop checks its new
    edges and its new entities in one batch apiece.
    """

    requested_ids = set(request.start_entity_ids) | set(request.target_entity_ids)
    node_rows = _projection_nodes(
        session,
        projection=projection,
        entity_ids=requested_ids,
    )
    for hidden_id in agent_hidden_ids(session, project_id, AssetKind.ENTITY, node_rows):
        node_rows.pop(hidden_id, None)
    present_ids = set(node_rows)
    present_starts = tuple(
        entity_id for entity_id in request.start_entity_ids if entity_id in present_ids
    )
    present_targets = {
        entity_id for entity_id in request.target_entity_ids if entity_id in present_ids
    }
    missing_starts = tuple(
        entity_id for entity_id in request.start_entity_ids if entity_id not in present_ids
    )
    missing_targets = tuple(
        entity_id for entity_id in request.target_entity_ids if entity_id not in present_ids
    )

    parents: dict[
        uuid.UUID,
        tuple[uuid.UUID | None, NetworkGraphProjectionEdge | None],
    ] = {entity_id: (None, None) for entity_id in present_starts}
    depths = {entity_id: 0 for entity_id in present_starts}
    node_ranks = {
        entity_id: row.lod_rank for entity_id, row in node_rows.items() if entity_id in parents
    }
    frontier = set(present_starts)
    node_limit_reached = False
    edge_probe_truncated = False
    hop_limit_reached = False

    for depth in range(1, request.max_hops + 1):
        if not frontier:
            break
        edge_rows, layer_truncated = _frontier_edges(
            session,
            projection=projection,
            frontier=frontier,
            direction=request.direction,
            relationship_types=request.relationship_types,
            limit=_edge_probe_limit(request.max_nodes),
        )
        edge_probe_truncated = edge_probe_truncated or layer_truncated
        hidden_edges = agent_hidden_ids(
            session,
            project_id,
            AssetKind.RELATIONSHIP,
            [edge.relationship_id for edge in edge_rows],
        )
        edge_rows = [edge for edge in edge_rows if edge.relationship_id not in hidden_edges]
        hidden_neighbors = agent_hidden_ids(
            session,
            project_id,
            AssetKind.ENTITY,
            {
                neighbor
                for edge in edge_rows
                for _current, neighbor in _edge_steps(
                    edge, frontier=frontier, direction=request.direction
                )
                if neighbor not in parents
            },
        )
        next_frontier: set[uuid.UUID] = set()
        for edge in edge_rows:
            for current, neighbor in _edge_steps(
                edge,
                frontier=frontier,
                direction=request.direction,
            ):
                if neighbor in parents or neighbor in hidden_neighbors:
                    continue
                if len(parents) >= request.max_nodes:
                    node_limit_reached = True
                    continue
                parents[neighbor] = (current, edge)
                depths[neighbor] = depth
                next_frontier.add(neighbor)
        if next_frontier:
            ranks = _projection_nodes(
                session,
                projection=projection,
                entity_ids=next_frontier,
            )
            node_ranks.update({entity_id: row.lod_rank for entity_id, row in ranks.items()})
            # A projection edge should never point outside its node table. Fail
            # closed if a damaged projection does: omit the orphan from paths.
            orphan_ids = next_frontier - set(ranks)
            for orphan_id in orphan_ids:
                parents.pop(orphan_id, None)
                depths.pop(orphan_id, None)
            next_frontier.difference_update(orphan_ids)
        frontier = next_frontier
        if present_targets and present_targets.issubset(parents):
            break
        if depth == request.max_hops and frontier:
            hop_limit_reached = True

    return TraversalResult(
        parents=parents,
        depths=depths,
        node_ranks=node_ranks,
        missing_start_ids=missing_starts,
        missing_target_ids=missing_targets,
        node_limit_reached=node_limit_reached,
        edge_probe_truncated=edge_probe_truncated,
        hop_limit_reached=hop_limit_reached,
    )


def reconstruct_path(
    result: TraversalResult,
    target_id: uuid.UUID,
) -> tuple[list[uuid.UUID], list[NetworkGraphProjectionEdge]] | None:
    """Reconstruct the selected target's shortest path from the BFS tree."""

    if target_id not in result.parents:
        return None
    nodes = [target_id]
    edges: list[NetworkGraphProjectionEdge] = []
    current = target_id
    while True:
        parent, edge = result.parents[current]
        if parent is None or edge is None:
            break
        nodes.append(parent)
        edges.append(edge)
        current = parent
    nodes.reverse()
    edges.reverse()
    return nodes, edges


def _projection_nodes(
    session: Session,
    *,
    projection: NetworkGraphProjection,
    entity_ids: set[uuid.UUID],
) -> dict[uuid.UUID, NetworkGraphProjectionNode]:
    if not entity_ids:
        return {}
    rows = session.exec(
        select(NetworkGraphProjectionNode)
        .where(col(NetworkGraphProjectionNode.projection_id) == projection.id)
        .where(col(NetworkGraphProjectionNode.entity_id).in_(tuple(entity_ids)))
    ).all()
    return {row.entity_id: row for row in rows}


def _frontier_edges(
    session: Session,
    *,
    projection: NetworkGraphProjection,
    frontier: set[uuid.UUID],
    direction: TraversalDirection,
    relationship_types: tuple[str, ...],
    limit: int,
) -> tuple[list[NetworkGraphProjectionEdge], bool]:
    rows: list[NetworkGraphProjectionEdge] = []
    truncated = False
    if direction in {"outbound", "both"}:
        outgoing = _directional_edges(
            session,
            projection=projection,
            frontier=frontier,
            endpoint="from",
            relationship_types=relationship_types,
            limit=limit,
        )
        truncated = truncated or len(outgoing) > limit
        rows.extend(outgoing[:limit])
    if direction in {"inbound", "both"}:
        incoming = _directional_edges(
            session,
            projection=projection,
            frontier=frontier,
            endpoint="to",
            relationship_types=relationship_types,
            limit=limit,
        )
        truncated = truncated or len(incoming) > limit
        rows.extend(incoming[:limit])

    deduped = {row.relationship_id: row for row in rows}
    ordered = sorted(
        deduped.values(),
        key=lambda row: (row.lod_rank, str(row.relationship_id)),
    )
    if len(ordered) > limit:
        truncated = True
    return ordered[:limit], truncated


def _directional_edges(
    session: Session,
    *,
    projection: NetworkGraphProjection,
    frontier: set[uuid.UUID],
    endpoint: Literal["from", "to"],
    relationship_types: tuple[str, ...],
    limit: int,
) -> list[NetworkGraphProjectionEdge]:
    endpoint_column = (
        col(NetworkGraphProjectionEdge.from_entity_id)
        if endpoint == "from"
        else col(NetworkGraphProjectionEdge.to_entity_id)
    )
    statement = (
        select(NetworkGraphProjectionEdge)
        .where(col(NetworkGraphProjectionEdge.projection_id) == projection.id)
        .where(endpoint_column.in_(tuple(frontier)))
    )
    if relationship_types:
        statement = statement.where(
            col(NetworkGraphProjectionEdge.relationship_type).in_(relationship_types)
        )
    return list(
        session.exec(
            statement.order_by(
                col(NetworkGraphProjectionEdge.lod_rank).asc(),
                col(NetworkGraphProjectionEdge.relationship_id).asc(),
            ).limit(limit + 1)
        ).all()
    )


def _edge_steps(
    edge: NetworkGraphProjectionEdge,
    *,
    frontier: set[uuid.UUID],
    direction: TraversalDirection,
) -> tuple[tuple[uuid.UUID, uuid.UUID], ...]:
    steps: list[tuple[uuid.UUID, uuid.UUID]] = []
    if direction in {"outbound", "both"} and edge.from_entity_id in frontier:
        steps.append((edge.from_entity_id, edge.to_entity_id))
    if direction in {"inbound", "both"} and edge.to_entity_id in frontier:
        steps.append((edge.to_entity_id, edge.from_entity_id))
    return tuple(steps)


def _edge_probe_limit(max_nodes: int) -> int:
    return min(
        MAX_EDGE_PROBE_PER_LAYER,
        max(MIN_EDGE_PROBE_PER_LAYER, max_nodes * EDGE_PROBE_PER_NODE),
    )


__all__ = [
    "TraversalDirection",
    "TraversalRequest",
    "TraversalResult",
    "reconstruct_path",
    "traverse_projection",
]
