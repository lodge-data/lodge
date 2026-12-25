"""Viewer-safe node rendering for projected shortest paths."""

from __future__ import annotations

import uuid

from sqlmodel import Session

from backend.core.network.projections.gated_counts import project_has_record_access
from backend.models.knowledge.entities import Entity
from backend.models.workspaces.network_graph_projections import (
    NetworkGraphProjection,
    NetworkGraphProjectionNode,
)
from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access.property_values import attach_readable_values
from backend.modules.permissions.data_access.public_embed import (
    public_embed_denials,
    redact_public_fields,
)


def _projected_graph_node_payloads(
    session: Session,
    *,
    projection: NetworkGraphProjection,
    path: list[str],
    entities: dict[uuid.UUID, Entity],
    node_rows: dict[uuid.UUID, NetworkGraphProjectionNode],
) -> list[dict]:
    """Graph payloads for the path's nodes, with the property values the caller may read.

    Open values come from ``entities.properties`` and readable restricted values
    are rejoined in one statement. A public read drops the fields embed refuses.
    Caller-dependent metrics are computed over the visible, countable graph.
    """
    caller_dependent = project_has_record_access(session, projection.project_id)
    payloads = [
        _projected_graph_node_payload(
            entities.get(uuid.UUID(node_id)),
            node_rows.get(uuid.UUID(node_id)),
            fallback_id=node_id,
            suppress_global_metrics=caller_dependent,
        )
        for node_id in path
    ]
    if caller_dependent:
        from backend.core.network.projections.viewer_requests import request_viewer_analysis

        analysis = request_viewer_analysis(
            session, projection, entity_ids=[uuid.UUID(value) for value in path]
        )
        for payload in payloads:
            payload["metrics"] = analysis.metrics.get(payload["id"], {})
    readable = [payload for payload in payloads if uuid.UUID(payload["id"]) in entities]
    attach_readable_values(session, AssetKind.ENTITY, readable)
    withheld = public_embed_denials(
        session, projection.project_id, AssetKind.ENTITY, list(entities)
    )
    for payload in readable:
        payload["properties"] = redact_public_fields(
            payload["properties"], withheld.get(uuid.UUID(payload["id"]), frozenset())
        )
    return payloads


def _projected_graph_node_payload(
    entity: Entity | None,
    projection_node: NetworkGraphProjectionNode | None,
    *,
    fallback_id: str,
    suppress_global_metrics: bool,
) -> dict:
    if entity is None:
        return {
            "id": fallback_id,
            "label": "?",
            "entity_type": "unknown",
            "properties": {},
            "mention_count": 0,
            "source_document_count": 0,
            "metrics": {"degree": 0, "pagerank": 0.0, "betweenness": 0.0, "community": 0},
        }
    metrics = {
        "degree": projection_node.degree if projection_node is not None else 0,
        "pagerank": (
            None
            if suppress_global_metrics
            else projection_node.pagerank
            if projection_node is not None
            else 0.0
        ),
        "betweenness": (
            None
            if suppress_global_metrics
            else projection_node.betweenness
            if projection_node is not None
            else 0.0
        ),
        "community": (
            None
            if suppress_global_metrics
            else projection_node.community
            if projection_node is not None
            else 0
        ),
    }
    payload = {
        "id": str(entity.id),
        "label": entity.canonical_name,
        "entity_type": entity.entity_type,
        "properties": dict(entity.properties or {}),
        "mention_count": entity.mention_count or 0,
        "source_document_count": len(entity.source_documents or []),
        "metrics": metrics,
    }
    if projection_node is not None:
        payload.update(
            {
                "x": projection_node.x,
                "y": projection_node.y,
                "lod_rank": projection_node.lod_rank,
            }
        )
    return payload
