"""Traversal results limited to what the agent may disclose."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from typing import Any

from sqlmodel import Session, col, select

from backend.core.agent.network_traversal.engine import (
    TraversalRequest,
    TraversalResult,
    reconstruct_path,
)
from backend.core.agent.network_traversal.sources import (
    collect_source_refs,
    projection_summary,
)
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.modules.ontology.read_models.service import (
    relationship_graph_metadata_lookup,
)


def render_result(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    projection: Any,
    request: TraversalRequest,
    traversal: TraversalResult,
    target_types: tuple[str, ...],
    max_results: int,
) -> dict[str, Any]:
    entities = _entities(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
        entity_ids=set(traversal.parents),
    )
    target_ids = _result_target_ids(
        request=request,
        traversal=traversal,
        entities=entities,
        target_types=target_types,
    )
    matched_count = len(target_ids)
    result_paths = [
        path
        for target_id in target_ids[:max_results]
        if (path := reconstruct_path(traversal, target_id)) is not None
    ]
    graph_node_ids = {node_id for nodes, _edges in result_paths for node_id in nodes}
    graph_node_ids.update(request.start_entity_ids)
    graph_edges = {edge.relationship_id: edge for _nodes, edges in result_paths for edge in edges}
    relationships = _relationships(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
        relationship_ids=set(graph_edges),
    )
    node_payloads = {
        entity_id: _node_payload(entity)
        for entity_id, entity in entities.items()
        if entity_id in graph_node_ids
    }
    metadata = relationship_graph_metadata_lookup(
        session,
        list(relationships.values()),
    )
    edge_payloads = {
        relationship_id: _edge_payload(
            projection_edge,
            relationships.get(relationship_id),
            metadata=metadata.get(str(relationship_id), {}),
        )
        for relationship_id, projection_edge in graph_edges.items()
    }
    paths = [
        _path_payload(
            nodes,
            edges,
            node_payloads=node_payloads,
            edge_payloads=edge_payloads,
        )
        for nodes, edges in result_paths
    ]
    source_refs, source_refs_truncated, source_ref_count = collect_source_refs(
        projection=projection,
        nodes=node_payloads,
        edges=edge_payloads,
    )
    truncation_reasons = _truncation_reasons(
        traversal=traversal,
        matched_count=matched_count,
        max_results=max_results,
        source_refs_truncated=source_refs_truncated,
    )
    unreached_targets = [
        str(entity_id)
        for entity_id in request.target_entity_ids
        if entity_id not in traversal.parents and entity_id not in traversal.missing_target_ids
    ]
    incomplete_search = (
        traversal.node_limit_reached
        or traversal.edge_probe_truncated
        or traversal.hop_limit_reached
    )
    ordered_nodes = sorted(
        node_payloads.values(),
        key=lambda node: (
            traversal.depths.get(uuid.UUID(node["id"]), 0),
            traversal.node_ranks.get(uuid.UUID(node["id"]), 0),
            node["id"],
        ),
    )
    ordered_edges = sorted(
        edge_payloads.values(),
        key=lambda edge: (edge["lod_rank"], edge["id"]),
    )
    return {
        "schema": "lodge.ontology.traversal.v1",
        "graph_projection": projection_summary(projection),
        "request": _request_payload(request, target_types, max_results),
        "paths": paths,
        "subgraph": {"nodes": ordered_nodes, "edges": ordered_edges},
        "workspace_payload": _workspace_payload(ordered_nodes, ordered_edges, paths),
        "missing_start_entity_ids": [str(value) for value in traversal.missing_start_ids],
        "missing_target_entity_ids": [str(value) for value in traversal.missing_target_ids],
        "unreachable_target_entity_ids": ([] if incomplete_search else unreached_targets),
        "indeterminate_target_entity_ids": (unreached_targets if incomplete_search else []),
        "stats": {
            "visited_nodes": len(traversal.parents),
            "matched_targets": matched_count,
            "returned_paths": len(paths),
            "returned_nodes": len(ordered_nodes),
            "returned_edges": len(ordered_edges),
        },
        "truncation": {
            "truncated": bool(truncation_reasons),
            "reasons": truncation_reasons,
        },
        "source_refs": source_refs,
        "source_refs_window": {
            "returned": len(source_refs),
            "total": source_ref_count,
            "truncated": source_refs_truncated,
        },
    }


def _result_target_ids(
    *,
    request: TraversalRequest,
    traversal: TraversalResult,
    entities: Mapping[uuid.UUID, Entity],
    target_types: tuple[str, ...],
) -> list[uuid.UUID]:
    start_ids = set(request.start_entity_ids)
    candidates = (
        [entity_id for entity_id in request.target_entity_ids if entity_id in traversal.parents]
        if request.target_entity_ids
        else [entity_id for entity_id in traversal.parents if entity_id not in start_ids]
    )
    if target_types:
        allowed = set(target_types)
        candidates = [
            entity_id
            for entity_id in candidates
            if entities.get(entity_id) is not None and entities[entity_id].entity_type in allowed
        ]
    return sorted(
        candidates,
        key=lambda entity_id: (
            traversal.depths[entity_id],
            traversal.node_ranks[entity_id],
            str(entity_id),
        ),
    )


def _entities(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    entity_ids: set[uuid.UUID],
) -> dict[uuid.UUID, Entity]:
    if not entity_ids:
        return {}
    statement = (
        select(Entity)
        .where(col(Entity.id).in_(tuple(entity_ids)))
        .where(col(Entity.project_id) == project_id)
        .where(col(Entity.archived_at).is_(None))
    )
    statement = (
        statement.where(col(Entity.tenant_id).is_(None))
        if tenant_id is None
        else statement.where(col(Entity.tenant_id) == tenant_id)
    )
    return {row.id: row for row in session.exec(statement).all()}


def _relationships(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    relationship_ids: set[uuid.UUID],
) -> dict[uuid.UUID, EntityRelationship]:
    if not relationship_ids:
        return {}
    statement = (
        select(EntityRelationship)
        .where(col(EntityRelationship.id).in_(tuple(relationship_ids)))
        .where(col(EntityRelationship.project_id) == project_id)
    )
    statement = (
        statement.where(col(EntityRelationship.tenant_id).is_(None))
        if tenant_id is None
        else statement.where(col(EntityRelationship.tenant_id) == tenant_id)
    )
    return {row.id: row for row in session.exec(statement).all()}


def _node_payload(entity: Entity) -> dict[str, Any]:
    return {
        "id": str(entity.id),
        "label": entity.canonical_name,
        "entity_type": entity.entity_type,
        "mention_count": entity.mention_count or 0,
        "confidence": entity.confidence,
        "review_status": entity.review_status,
        "source_asset_kind": entity.source_asset_kind,
        "source_asset_id": (
            str(entity.source_asset_id) if entity.source_asset_id is not None else None
        ),
        "source_locator": entity.source_locator,
    }


def _edge_payload(
    projection_edge: Any,
    relationship: EntityRelationship | None,
    *,
    metadata: Mapping[str, Any],
) -> dict[str, Any]:
    source = metadata.get("source")
    source_data = source if isinstance(source, Mapping) else {}
    freshness = metadata.get("freshness")
    freshness_data = freshness if isinstance(freshness, Mapping) else {}
    return {
        "id": str(projection_edge.relationship_id),
        "source": str(projection_edge.from_entity_id),
        "target": str(projection_edge.to_entity_id),
        "relationship_type": (
            relationship.relationship_type
            if relationship is not None
            else projection_edge.relationship_type
        ),
        "lod_rank": projection_edge.lod_rank,
        "confidence": metadata.get("confidence"),
        "review_status": metadata.get("review_status"),
        "freshness_status": freshness_data.get("status"),
        "evidence_count": metadata.get("evidence_count", 0),
        "source_asset_kind": source_data.get("asset_kind"),
        "source_asset_id": source_data.get("asset_id"),
        "source_locator": relationship.source_locator if relationship is not None else None,
        "valid_from": relationship.valid_from if relationship is not None else None,
        "valid_to": relationship.valid_to if relationship is not None else None,
    }


def _path_payload(
    nodes: list[uuid.UUID],
    edges: list[Any],
    *,
    node_payloads: Mapping[uuid.UUID, dict[str, Any]],
    edge_payloads: Mapping[uuid.UUID, dict[str, Any]],
) -> dict[str, Any]:
    steps = []
    for index, edge in enumerate(edges):
        current_id = nodes[index]
        next_id = nodes[index + 1]
        steps.append(
            {
                "from": node_payloads[current_id],
                "relationship": edge_payloads[edge.relationship_id],
                "to": node_payloads[next_id],
                "traversal_direction": (
                    "outbound" if edge.from_entity_id == current_id else "inbound"
                ),
            }
        )
    return {
        "start_entity_id": str(nodes[0]),
        "end_entity_id": str(nodes[-1]),
        "hops": len(edges),
        "node_ids": [str(value) for value in nodes],
        "relationship_ids": [str(edge.relationship_id) for edge in edges],
        "steps": steps,
    }


def _truncation_reasons(
    *,
    traversal: TraversalResult,
    matched_count: int,
    max_results: int,
    source_refs_truncated: bool,
) -> list[str]:
    reasons: list[str] = []
    if traversal.node_limit_reached:
        reasons.append("max_nodes")
    if traversal.edge_probe_truncated:
        reasons.append("edge_probe_limit")
    if traversal.hop_limit_reached:
        reasons.append("max_hops")
    if matched_count > max_results:
        reasons.append("max_results")
    if source_refs_truncated:
        reasons.append("source_ref_limit")
    return reasons


def _request_payload(
    request: TraversalRequest,
    target_types: tuple[str, ...],
    max_results: int,
) -> dict[str, Any]:
    return {
        "start_entity_ids": [str(value) for value in request.start_entity_ids],
        "target_entity_ids": [str(value) for value in request.target_entity_ids],
        "target_entity_types": list(target_types),
        "relationship_types": list(request.relationship_types),
        "direction": request.direction,
        "max_hops": request.max_hops,
        "max_nodes": request.max_nodes,
        "max_results": max_results,
    }


def _workspace_payload(
    nodes: list[dict[str, Any]],
    edges: list[dict[str, Any]],
    paths: list[dict[str, Any]],
) -> dict[str, Any]:
    return {
        "include_subgraph": {
            "nodes": [
                {
                    "id": node["id"],
                    "label": node["label"],
                    "entity_type": node["entity_type"],
                }
                for node in nodes
            ],
            "edges": [
                {
                    "id": edge["id"],
                    "source": edge["source"],
                    "target": edge["target"],
                    "relationship_type": edge["relationship_type"],
                }
                for edge in edges
            ],
        },
        "highlight_nodes": {
            "entity_ids": [path["end_entity_id"] for path in paths],
            "label": "Traversal matches",
        },
    }


__all__ = ["render_result"]
