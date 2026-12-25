"""Count helpers for network graph projection materialization."""

from __future__ import annotations

import uuid

from sqlalchemy import func, text
from sqlmodel import Session, col, select

from backend.models.workspaces.network_graph_projections import (
    NetworkGraphProjectionEdge,
    NetworkGraphProjectionNode,
)


def projection_row_count(
    session: Session,
    model: type[NetworkGraphProjectionNode] | type[NetworkGraphProjectionEdge],
    projection_id: uuid.UUID,
) -> int:
    value = session.exec(
        select(func.count(col(model.id))).where(col(model.projection_id) == projection_id)
    ).one()
    return int(value or 0)


def projection_community_count(session: Session, projection_id: uuid.UUID) -> int:
    value = session.exec(
        select(func.count(func.distinct(col(NetworkGraphProjectionNode.community)))).where(
            col(NetworkGraphProjectionNode.projection_id) == projection_id
        )
    ).one()
    return int(value or 0)


def projection_relationship_pair_count(session: Session, projection_id: uuid.UUID) -> int:
    value = session.execute(
        text(
            """
            SELECT count(*)::bigint
            FROM (
                SELECT 1
                FROM network_graph_projection_edges
                WHERE projection_id = :projection_id
                GROUP BY from_entity_id, to_entity_id
            ) relationship_pairs
            """
        ),
        {"projection_id": projection_id},
    ).scalar_one()
    return int(value or 0)
