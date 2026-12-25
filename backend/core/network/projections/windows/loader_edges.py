"""Edge and node batch queries used by ego/window projection loaders."""

from __future__ import annotations

import uuid
from typing import Sequence

from sqlalchemy import ColumnElement, or_
from sqlmodel import Session, col, select

from backend.models.knowledge.entities import Entity
from backend.models.workspaces.network_graph_projections import (
    NetworkGraphProjection,
    NetworkGraphProjectionEdge,
    NetworkGraphProjectionNode,
)


def _projected_node_rows_by_entity_id(
    session: Session,
    *,
    projection: NetworkGraphProjection,
    entity_ids: set[uuid.UUID],
    entity_types: set[str] | None = None,
    min_mention_count: int = 1,
    property_clauses: Sequence[ColumnElement[bool]] = (),
) -> dict[uuid.UUID, NetworkGraphProjectionNode]:
    if not entity_ids:
        return {}
    stmt = (
        select(NetworkGraphProjectionNode)
        .join(Entity, col(Entity.id) == col(NetworkGraphProjectionNode.entity_id))
        .where(col(NetworkGraphProjectionNode.projection_id) == projection.id)
        .where(col(NetworkGraphProjectionNode.entity_id).in_(tuple(entity_ids)))
        .where(col(Entity.archived_at).is_(None))
        .where(col(Entity.mention_count) >= min_mention_count)
    )
    if entity_types:
        stmt = stmt.where(col(Entity.entity_type).in_(tuple(entity_types)))
    for clause in property_clauses:
        stmt = stmt.where(clause)
    rows = session.exec(stmt).all()
    return {row.entity_id: row for row in rows}


def _projected_edges_between(
    session: Session,
    *,
    projection: NetworkGraphProjection,
    entity_ids: set[uuid.UUID],
    max_edges: int,
    relationship_types: set[str] | None = None,
) -> tuple[list[NetworkGraphProjectionEdge], bool]:
    if not entity_ids:
        return [], False
    selected_ids = tuple(entity_ids)
    stmt = (
        select(NetworkGraphProjectionEdge)
        .where(col(NetworkGraphProjectionEdge.projection_id) == projection.id)
        .where(col(NetworkGraphProjectionEdge.from_entity_id).in_(selected_ids))
        .where(col(NetworkGraphProjectionEdge.to_entity_id).in_(selected_ids))
        .order_by(col(NetworkGraphProjectionEdge.lod_rank).asc())
        .limit(max_edges + 1)
    )
    if relationship_types:
        stmt = stmt.where(
            col(NetworkGraphProjectionEdge.relationship_type).in_(tuple(relationship_types))
        )
    edge_rows = list(session.exec(stmt).all())
    return edge_rows[:max_edges], len(edge_rows) > max_edges


def _projected_adjacent_edges(
    session: Session,
    *,
    projection: NetworkGraphProjection,
    frontier_ids: set[uuid.UUID],
    limit: int,
    relationship_types: set[str] | None = None,
) -> tuple[list[NetworkGraphProjectionEdge], bool]:
    if not frontier_ids:
        return [], False
    frontier = tuple(frontier_ids)
    outgoing_stmt = (
        select(NetworkGraphProjectionEdge)
        .where(col(NetworkGraphProjectionEdge.projection_id) == projection.id)
        .where(col(NetworkGraphProjectionEdge.from_entity_id).in_(frontier))
        .order_by(col(NetworkGraphProjectionEdge.lod_rank).asc())
        .limit(limit + 1)
    )
    incoming_stmt = (
        select(NetworkGraphProjectionEdge)
        .where(col(NetworkGraphProjectionEdge.projection_id) == projection.id)
        .where(col(NetworkGraphProjectionEdge.to_entity_id).in_(frontier))
        .order_by(col(NetworkGraphProjectionEdge.lod_rank).asc())
        .limit(limit + 1)
    )
    if relationship_types:
        outgoing_stmt = outgoing_stmt.where(
            col(NetworkGraphProjectionEdge.relationship_type).in_(tuple(relationship_types))
        )
        incoming_stmt = incoming_stmt.where(
            col(NetworkGraphProjectionEdge.relationship_type).in_(tuple(relationship_types))
        )
    outgoing = list(session.exec(outgoing_stmt).all())
    incoming = list(session.exec(incoming_stmt).all())
    deduped = {row.relationship_id: row for row in outgoing[:limit] + incoming[:limit]}
    rows = sorted(deduped.values(), key=lambda row: (row.lod_rank, str(row.relationship_id)))
    truncated = len(outgoing) > limit or len(incoming) > limit or len(rows) > limit
    return rows[:limit], truncated


def _edges_touching_with_context(
    session: Session,
    *,
    projection: NetworkGraphProjection,
    matched_entity_ids: set[uuid.UUID],
    max_edges: int,
    relationship_types: set[str] | None = None,
) -> tuple[list[NetworkGraphProjectionNode], list[NetworkGraphProjectionEdge], bool]:
    """Edges touching the filtered node set, plus the nodes they land on.

    A filter selects a node SET; requiring BOTH endpoints to match makes any
    filter on a property only one side carries return zero edges (a
    person-only ``sport_code`` against person->institution edges), and in ego
    mode -- where the centre may itself be filtered out -- returns nothing at
    all. Keeping an edge when EITHER endpoint matched is what an operator
    means by "filter"; the counterpart nodes come back as context so every
    kept edge has somewhere to land.
    """
    if not matched_entity_ids:
        return [], [], False
    selected = tuple(matched_entity_ids)
    stmt = (
        select(NetworkGraphProjectionEdge)
        .where(col(NetworkGraphProjectionEdge.projection_id) == projection.id)
        .where(
            or_(
                col(NetworkGraphProjectionEdge.from_entity_id).in_(selected),
                col(NetworkGraphProjectionEdge.to_entity_id).in_(selected),
            )
        )
        .order_by(col(NetworkGraphProjectionEdge.lod_rank).asc())
        .limit(max_edges + 1)
    )
    if relationship_types:
        stmt = stmt.where(
            col(NetworkGraphProjectionEdge.relationship_type).in_(tuple(relationship_types))
        )
    edge_rows = list(session.exec(stmt).all())
    has_more = len(edge_rows) > max_edges
    edge_rows = edge_rows[:max_edges]

    context_ids = {
        endpoint
        for row in edge_rows
        for endpoint in (row.from_entity_id, row.to_entity_id)
        if endpoint not in matched_entity_ids
    }
    if not context_ids:
        return [], edge_rows, has_more
    context_rows = list(
        session.exec(
            select(NetworkGraphProjectionNode)
            .where(col(NetworkGraphProjectionNode.projection_id) == projection.id)
            .where(col(NetworkGraphProjectionNode.entity_id).in_(tuple(context_ids)))
        ).all()
    )
    return context_rows, edge_rows, has_more
