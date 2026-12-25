"""Projection-backed network metrics for entity detail routes.

``degree``, ``in_degree`` and ``out_degree`` count an entity's edges, so they are
counted over the edges the caller may aggregate: row-level security leaves out
the edges and neighbours the caller cannot read, and the ``aggregate``
requirements of the entity, its edges and its neighbours are asked in one
batched admission per kind. An entity whose own record refuses ``aggregate``
reports ``withheld`` and no figures.

``pagerank``, ``betweenness`` and ``community`` are recomputed over the
caller's visible, countable projection whenever record access can differ.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import text
from sqlmodel import Session, col, select

from backend.core.network.projections.gated_counts import project_has_record_access
from backend.models.workspaces.network_graph_projections import (
    NetworkGraphProjection,
    NetworkGraphProjectionNode,
)

# One index-driven scan per direction: an OR across the two endpoint columns
# can use neither ``(projection_id, from_entity_id)`` nor its ``to`` twin.
_INCIDENT_EDGES_SQL = text(
    """
    SELECT edge.relationship_id, edge.from_entity_id, edge.to_entity_id
    FROM network_graph_projection_edges edge
    WHERE edge.projection_id = :projection_id AND edge.from_entity_id = :entity_id
    UNION ALL
    SELECT edge.relationship_id, edge.from_entity_id, edge.to_entity_id
    FROM network_graph_projection_edges edge
    WHERE edge.projection_id = :projection_id AND edge.to_entity_id = :entity_id
      AND edge.from_entity_id <> :entity_id
    """
)


def projected_entity_metrics(
    session: Session,
    *,
    projection: NetworkGraphProjection,
    entity_id: uuid.UUID,
) -> dict[str, Any]:
    """Return one entity's network metrics from the persisted projection."""

    node = session.exec(
        select(NetworkGraphProjectionNode)
        .where(col(NetworkGraphProjectionNode.projection_id) == projection.id)
        .where(col(NetworkGraphProjectionNode.entity_id) == entity_id)
        .limit(1)
    ).one_or_none()
    if node is None:
        return {
            "status": "not_in_projection",
            "source": "network_graph_projection",
        }
    caller_dependent = project_has_record_access(session, projection.project_id)
    if caller_dependent:
        from backend.modules.assets.types import AssetKind
        from backend.modules.permissions.data_access.record_admission import hidden_ids

        if hidden_ids(session, projection.project_id, AssetKind.ENTITY, [entity_id], "aggregate"):
            return {"status": "withheld", "source": "network_graph_projection"}
        from backend.core.network.projections.viewer_requests import request_viewer_analysis

        analysis = request_viewer_analysis(session, projection, entity_ids=[entity_id])
        metrics = analysis.metrics.get(str(entity_id))
        if metrics is None:
            return {"status": "withheld", "source": "network_graph_projection"}
        return {
            "status": "fresh",
            "source": "network_graph_projection",
            **metrics,
            "in_degree": analysis.in_degree.get(str(entity_id), 0),
            "out_degree": analysis.out_degree.get(str(entity_id), 0),
            "lod_rank": node.lod_rank,
        }
    edges = session.execute(
        _INCIDENT_EDGES_SQL, {"projection_id": projection.id, "entity_id": entity_id}
    ).all()
    out_degree = sum(1 for row in edges if row.from_entity_id == entity_id)
    in_degree = sum(1 for row in edges if row.to_entity_id == entity_id)
    return {
        "status": "fresh",
        "source": "network_graph_projection",
        "degree": int(node.degree or 0),
        "pagerank": node.pagerank,
        "betweenness": node.betweenness,
        "community": node.community,
        "in_degree": in_degree,
        "out_degree": out_degree,
        "lod_rank": node.lod_rank,
    }


__all__ = ["projected_entity_metrics"]
