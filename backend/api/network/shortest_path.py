"""Projection-backed shortest-path helpers for network API routes."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import HTTPException
from sqlmodel import Session, col, select

from backend.api.network.shortest_path_nodes import (
    _projected_graph_node_payloads,
)
from backend.core.network.projections import projection_meta
from backend.core.network.projections.gated_counts import (
    gated_projection_counts,
)
from backend.core.network.projections.windows.loader_tile_policy import (
    operation_hidden_records,
)
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.workspaces.network_graph_projections import (
    NetworkGraphProjection,
    NetworkGraphProjectionEdge,
    NetworkGraphProjectionNode,
)
from backend.modules.ontology.read_models.service import (
    relationship_graph_edge_payload,
    relationship_graph_metadata_lookup,
)

PROJECTED_SHORTEST_PATH_MAX_DEPTH = 8
PROJECTED_SHORTEST_PATH_MAX_EDGES_PER_LAYER = 250_000
PROJECTED_SHORTEST_PATH_MAX_FRONTIER = 25_000
PROJECTED_SHORTEST_PATH_MAX_VISITED = 100_000


def _projected_shortest_path_response(
    session: Session,
    *,
    projection: NetworkGraphProjection,
    source_id: uuid.UUID,
    target_id: uuid.UUID,
    graph_projection_meta: dict[str, Any] | None = None,
) -> dict:
    """Find a shortest path from the persisted projection read model.

    The projection stores the indexed graph read model used by the UI, so
    shortest path never builds a live full NetworkX graph for project-scale
    entity workspaces. Every read runs on the caller's governed session, so
    the search only walks nodes and edges the caller may read; a public read
    also refuses to walk through embed-refused records. An endpoint the caller
    may not use is reported exactly like one that is not in the graph.
    """

    endpoint_rows = session.exec(
        select(NetworkGraphProjectionNode)
        .where(col(NetworkGraphProjectionNode.projection_id) == projection.id)
        .where(col(NetworkGraphProjectionNode.entity_id).in_((source_id, target_id)))
    ).all()
    endpoint_ids = {row.entity_id for row in endpoint_rows}
    hidden_endpoints, _ = operation_hidden_records(
        session, projection, entity_ids=list(endpoint_ids), relationship_ids=[]
    )
    endpoint_ids -= hidden_endpoints
    if source_id not in endpoint_ids:
        raise HTTPException(status_code=404, detail="Source entity not in graph")
    if target_id not in endpoint_ids:
        raise HTTPException(status_code=404, detail="Target entity not in graph")

    path_result = _projected_bfs_path(
        session,
        projection=projection,
        source_id=source_id,
        target_id=target_id,
    )
    path = path_result.path
    if path is None:
        entities = _entities_by_id(session, {source_id, target_id})
        return {
            "path": [],
            "length": -1,
            "edges": [],
            "nodes": [],
            "from": _shortest_path_node_payload(
                entities.get(source_id), fallback_id=str(source_id)
            ),
            "to": _shortest_path_node_payload(entities.get(target_id), fallback_id=str(target_id)),
            "graph": _empty_path_graph(
                projection,
                session=session,
                graph_projection_meta=graph_projection_meta,
            ),
        }

    path_edge_rows = path_result.edges
    path_entity_ids = {uuid.UUID(node_id) for node_id in path}
    node_rows = _projected_node_rows_for_path(
        session,
        projection=projection,
        entity_ids=path_entity_ids,
    )
    entities = _entities_by_id(session, path_entity_ids)
    relationship_ids = {row.relationship_id for row in path_edge_rows}
    relationships = list(
        session.exec(
            select(EntityRelationship).where(col(EntityRelationship.id).in_(relationship_ids))
        ).all()
    )
    relationships_by_id = {row.id: row for row in relationships}
    relationship_metadata = relationship_graph_metadata_lookup(session, relationships)

    path_nodes = [
        _shortest_path_node_payload(entities.get(uuid.UUID(node_id)), fallback_id=node_id)
        for node_id in path
    ]
    path_edges: list[dict] = []
    graph_edges: list[dict] = []
    relationship_type_counts: dict[str, int] = {}
    for index, edge_row in enumerate(path_edge_rows, start=1):
        source_node = path[index - 1]
        target_node = path[index]
        relationship = relationships_by_id.get(edge_row.relationship_id)
        data = _projected_relationship_data(relationship, relationship_metadata)
        relationship_type = str(data["relationship_type"])
        relationship_type_counts[relationship_type] = (
            relationship_type_counts.get(relationship_type, 0) + 1
        )
        source_entity = entities.get(uuid.UUID(source_node))
        target_entity = entities.get(uuid.UUID(target_node))
        path_edges.append(
            {
                "source": source_node,
                "source_name": source_entity.canonical_name if source_entity else "?",
                "target": target_node,
                "target_name": target_entity.canonical_name if target_entity else "?",
                "relationship_type": relationship_type,
            }
        )
        graph_edge = {
            "id": str(edge_row.relationship_id),
            "source": source_node,
            "target": target_node,
            "relationship_type": relationship_type,
            "lod_rank": edge_row.lod_rank,
            "source_community": edge_row.source_community,
            "target_community": edge_row.target_community,
            "intra_community": edge_row.intra_community,
        }
        graph_edge.update(relationship_graph_edge_payload(data))
        graph_edges.append(graph_edge)

    graph_nodes = _projected_graph_node_payloads(
        session, projection=projection, path=path, entities=entities, node_rows=node_rows
    )
    communities = {node["id"]: node.get("metrics", {}).get("community") for node in graph_nodes}
    for edge in graph_edges:
        source_group = communities.get(edge["source"])
        target_group = communities.get(edge["target"])
        edge.update(
            source_community=source_group,
            target_community=target_group,
            intra_community=source_group is not None and source_group == target_group,
        )
    type_counts: dict[str, int] = {}
    for node in graph_nodes:
        entity_type = node.get("entity_type")
        if isinstance(entity_type, str):
            type_counts[entity_type] = type_counts.get(entity_type, 0) + 1

    path_counts = gated_projection_counts(session, projection)
    return {
        "path": path,
        "length": len(path) - 1,
        "edges": path_edges,
        "nodes": path_nodes,
        "from": path_nodes[0],
        "to": path_nodes[-1],
        "graph": {
            "nodes": graph_nodes,
            "edges": graph_edges,
            "meta": {
                # Counted over the records this caller may count: raw totals
                # differenced against the payload would say how much is hidden.
                "total_entities": path_counts.entities,
                "total_relationships": path_counts.relationships,
                "returned_nodes": len(graph_nodes),
                "returned_edges": len(graph_edges),
                "communities_detected": path_counts.communities,
                "type_counts": type_counts,
                "relationship_type_counts": relationship_type_counts,
                "graph_window": {
                    "mode": "path",
                    "max_nodes": len(graph_nodes),
                    "max_edges": len(graph_edges),
                    "has_more_nodes": False,
                    "has_more_edges": False,
                },
                "graph_projection": _graph_projection_meta(
                    projection,
                    graph_projection_meta=graph_projection_meta,
                ),
            },
        },
    }


def _graph_projection_meta(
    projection: NetworkGraphProjection,
    *,
    graph_projection_meta: dict[str, Any] | None,
) -> dict[str, Any]:
    return (
        dict(graph_projection_meta)
        if graph_projection_meta is not None
        else projection_meta(projection, status="fresh")
    )


class _ProjectedPathResult:
    def __init__(
        self,
        *,
        path: list[str] | None,
        edges: list[NetworkGraphProjectionEdge],
    ) -> None:
        self.path = path
        self.edges = edges


def _projected_bfs_path(
    session: Session,
    *,
    projection: NetworkGraphProjection,
    source_id: uuid.UUID,
    target_id: uuid.UUID,
) -> _ProjectedPathResult:
    if source_id == target_id:
        return _ProjectedPathResult(path=[str(source_id)], edges=[])

    parents: dict[uuid.UUID, tuple[uuid.UUID | None, NetworkGraphProjectionEdge | None]] = {
        source_id: (None, None)
    }
    frontier: set[uuid.UUID] = {source_id}
    for _depth in range(PROJECTED_SHORTEST_PATH_MAX_DEPTH):
        if not frontier:
            return _ProjectedPathResult(path=None, edges=[])
        if len(frontier) > PROJECTED_SHORTEST_PATH_MAX_FRONTIER:
            raise HTTPException(
                status_code=422,
                detail="shortest path projection frontier exceeded bounded traversal limit",
            )
        edge_rows, layer_truncated = _projected_frontier_edge_rows(
            session,
            projection=projection,
            frontier=frontier,
            limit=PROJECTED_SHORTEST_PATH_MAX_EDGES_PER_LAYER,
        )
        if layer_truncated:
            raise HTTPException(
                status_code=422,
                detail="shortest path projection edge layer exceeded bounded traversal limit",
            )
        candidate_ids = {
            edge.to_entity_id if edge.from_entity_id in frontier else edge.from_entity_id
            for edge in edge_rows
        }
        denied_candidates, denied_edges = operation_hidden_records(
            session,
            projection,
            entity_ids=list(candidate_ids),
            relationship_ids=[edge.relationship_id for edge in edge_rows],
        )
        next_frontier: set[uuid.UUID] = set()
        for edge in edge_rows:
            if edge.from_entity_id in frontier:
                current = edge.from_entity_id
                neighbor = edge.to_entity_id
            elif edge.to_entity_id in frontier:
                current = edge.to_entity_id
                neighbor = edge.from_entity_id
            else:
                continue
            if neighbor in denied_candidates or edge.relationship_id in denied_edges:
                continue
            if neighbor in parents:
                continue
            parents[neighbor] = (current, edge)
            if neighbor == target_id:
                return _reconstruct_projected_path(parents, target_id)
            next_frontier.add(neighbor)
            if len(parents) > PROJECTED_SHORTEST_PATH_MAX_VISITED:
                raise HTTPException(
                    status_code=422,
                    detail="shortest path projection traversal exceeded visited-node limit",
                )
        frontier = next_frontier
    return _ProjectedPathResult(path=None, edges=[])


def _projected_frontier_edge_rows(
    session: Session,
    *,
    projection: NetworkGraphProjection,
    frontier: set[uuid.UUID],
    limit: int,
) -> tuple[list[NetworkGraphProjectionEdge], bool]:
    frontier_tuple = tuple(frontier)
    outgoing = list(
        session.exec(
            select(NetworkGraphProjectionEdge)
            .where(col(NetworkGraphProjectionEdge.projection_id) == projection.id)
            .where(col(NetworkGraphProjectionEdge.from_entity_id).in_(frontier_tuple))
            .order_by(col(NetworkGraphProjectionEdge.lod_rank).asc())
            .limit(limit + 1)
        ).all()
    )
    incoming = list(
        session.exec(
            select(NetworkGraphProjectionEdge)
            .where(col(NetworkGraphProjectionEdge.projection_id) == projection.id)
            .where(col(NetworkGraphProjectionEdge.to_entity_id).in_(frontier_tuple))
            .order_by(col(NetworkGraphProjectionEdge.lod_rank).asc())
            .limit(limit + 1)
        ).all()
    )
    deduped = {row.relationship_id: row for row in outgoing[:limit] + incoming[:limit]}
    rows = sorted(deduped.values(), key=lambda row: (row.lod_rank, str(row.relationship_id)))
    truncated = len(outgoing) > limit or len(incoming) > limit or len(rows) > limit
    return rows[:limit], truncated


def _reconstruct_projected_path(
    parents: dict[uuid.UUID, tuple[uuid.UUID | None, NetworkGraphProjectionEdge | None]],
    target_id: uuid.UUID,
) -> _ProjectedPathResult:
    path_ids: list[uuid.UUID] = [target_id]
    edge_rows: list[NetworkGraphProjectionEdge] = []
    current = target_id
    while True:
        parent, edge = parents[current]
        if parent is None:
            break
        if edge is None:
            raise RuntimeError("projected path parent is missing edge metadata")
        edge_rows.append(edge)
        path_ids.append(parent)
        current = parent
    path_ids.reverse()
    edge_rows.reverse()
    return _ProjectedPathResult(path=[str(entity_id) for entity_id in path_ids], edges=edge_rows)


def _projected_node_rows_for_path(
    session: Session,
    *,
    projection: NetworkGraphProjection,
    entity_ids: set[uuid.UUID],
) -> dict[uuid.UUID, NetworkGraphProjectionNode]:
    rows = session.exec(
        select(NetworkGraphProjectionNode)
        .where(col(NetworkGraphProjectionNode.projection_id) == projection.id)
        .where(col(NetworkGraphProjectionNode.entity_id).in_(tuple(entity_ids)))
    ).all()
    return {row.entity_id: row for row in rows}


def _entities_by_id(
    session: Session,
    entity_ids: set[uuid.UUID],
) -> dict[uuid.UUID, Entity]:
    """The path's entities, read on the governed session."""
    rows = session.exec(select(Entity).where(col(Entity.id).in_(tuple(entity_ids)))).all()
    return {row.id: row for row in rows}


def _projected_relationship_data(
    relationship: EntityRelationship | None,
    metadata: dict[str, dict],
) -> dict:
    if relationship is None:
        return {"id": "", "relationship_type": "related_to", "properties": {}}
    return {
        "id": str(relationship.id),
        "relationship_type": relationship.relationship_type,
        "properties": relationship.properties or {},
        **metadata.get(str(relationship.id), {}),
    }


def _shortest_path_node_payload(entity: Entity | None, *, fallback_id: str) -> dict:
    if entity is None:
        return {"id": fallback_id, "label": "?", "entity_type": None}
    return {
        "id": str(entity.id),
        "label": entity.canonical_name,
        "entity_type": entity.entity_type,
    }


def _empty_path_graph(
    projection: NetworkGraphProjection,
    *,
    session: Session,
    graph_projection_meta: dict[str, Any] | None = None,
) -> dict:
    empty_counts = gated_projection_counts(session, projection)
    return {
        "nodes": [],
        "edges": [],
        "meta": {
            # Counted over the caller's countable records, like the blocked
            # response in projection_state: an empty payload makes the totals
            # the only thing the caller gets.
            "total_entities": empty_counts.entities,
            "total_relationships": empty_counts.relationships,
            "returned_nodes": 0,
            "returned_edges": 0,
            "communities_detected": empty_counts.communities,
            "type_counts": {},
            "relationship_type_counts": {},
            "graph_window": {
                "mode": "path",
                "max_nodes": 0,
                "max_edges": 0,
                "has_more_nodes": False,
                "has_more_edges": False,
            },
            "graph_projection": _graph_projection_meta(
                projection,
                graph_projection_meta=graph_projection_meta,
            ),
        },
    }


__all__ = ["_projected_shortest_path_response"]
