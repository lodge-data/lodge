"""Ego-network (center-entity) node expansion for projection window loading."""

from __future__ import annotations

import uuid
from typing import Sequence

from sqlalchemy import ColumnElement
from sqlmodel import Session, col, select

from backend.core.network.projections.windows.loader_edges import (
    _projected_adjacent_edges,
    _projected_node_rows_by_entity_id,
)
from backend.models.knowledge.entities import Entity
from backend.models.workspaces.network_graph_projections import (
    NetworkGraphProjection,
    NetworkGraphProjectionNode,
)


def _projected_focus_node_rows(
    session: Session,
    *,
    projection: NetworkGraphProjection,
    center_entity_ids: Sequence[uuid.UUID],
    hops: int,
    max_nodes: int,
    max_edges: int,
    entity_types: set[str] | None = None,
    relationship_types: set[str] | None = None,
    min_mention_count: int = 1,
    property_clauses: Sequence[ColumnElement[bool]] = (),
) -> tuple[list[NetworkGraphProjectionNode], bool, bool, int]:
    """Load a projection-backed ego window without materializing the full graph."""

    center_stmt = (
        select(NetworkGraphProjectionNode)
        .join(Entity, col(Entity.id) == col(NetworkGraphProjectionNode.entity_id))
        .where(col(NetworkGraphProjectionNode.projection_id) == projection.id)
        .where(col(NetworkGraphProjectionNode.entity_id).in_(tuple(center_entity_ids)))
        .where(col(Entity.archived_at).is_(None))
        .where(col(Entity.mention_count) >= min_mention_count)
    )
    if entity_types:
        center_stmt = center_stmt.where(col(Entity.entity_type).in_(tuple(entity_types)))
    for clause in property_clauses:
        center_stmt = center_stmt.where(clause)
    center_rows = session.exec(center_stmt).all()
    # Zero hops is the centers alone.
    window_hops = max(0, hops)
    if not center_rows:
        # Missing means NONE of the requested centers survive the filters;
        # a partial hit expands from whichever centers do.
        return [], False, True, window_hops

    seed_ids = {row.entity_id for row in center_rows}
    selected_ids: set[uuid.UUID] = set(seed_ids)
    frontier: set[uuid.UUID] = set(seed_ids)
    has_more_nodes = False
    # Probe more adjacent edges than the final render edge cap needs. A
    # high-degree center can have thousands of edges to nodes already in
    # the window; the multiplier gives the node budget enough candidates
    # while still keeping each hop bounded by indexed edge rows.
    edge_probe_limit = max(max_nodes * 8, min(max_edges + 1, 50_000), 256)

    for _hop in range(window_hops):
        if not frontier or len(selected_ids) >= max_nodes:
            break
        adjacent_edges, adjacent_truncated = _projected_adjacent_edges(
            session,
            projection=projection,
            frontier_ids=frontier,
            limit=edge_probe_limit,
            relationship_types=relationship_types,
        )
        candidate_ids: set[uuid.UUID] = set()
        for edge_row in adjacent_edges:
            if edge_row.from_entity_id in selected_ids:
                candidate_ids.add(edge_row.to_entity_id)
            if edge_row.to_entity_id in selected_ids:
                candidate_ids.add(edge_row.from_entity_id)
        candidate_ids.difference_update(selected_ids)
        if not candidate_ids:
            has_more_nodes = has_more_nodes or adjacent_truncated
            break

        candidate_rows = sorted(
            _projected_node_rows_by_entity_id(
                session,
                projection=projection,
                entity_ids=candidate_ids,
                entity_types=entity_types,
                min_mention_count=min_mention_count,
                property_clauses=property_clauses,
            ).values(),
            key=lambda row: (row.lod_rank, str(row.entity_id)),
        )
        remaining = max_nodes - len(selected_ids)
        if len(candidate_rows) > remaining or adjacent_truncated:
            has_more_nodes = True
        added_rows = candidate_rows[:remaining]
        frontier = {row.entity_id for row in added_rows}
        selected_ids.update(frontier)

    node_lookup = _projected_node_rows_by_entity_id(
        session,
        projection=projection,
        entity_ids=selected_ids,
        entity_types=entity_types,
        min_mention_count=min_mention_count,
        property_clauses=property_clauses,
    )
    node_rows = list(node_lookup.values())
    node_rows.sort(
        key=lambda row: (
            0 if row.entity_id in seed_ids else 1,
            row.lod_rank,
            str(row.entity_id),
        )
    )
    return node_rows, has_more_nodes, False, window_hops
