"""Serialization of one bounded public graph window."""

from __future__ import annotations

import uuid
from typing import Any


def public_window_payload(
    scope: Any,
    codec: Any,
    nodes: list[Any],
    edges: list[Any],
    window_meta: dict[str, Any],
    *,
    type_counts: dict[str, int],
    relationship_type_counts: dict[str, int],
    counts: Any,
) -> dict[str, Any]:
    public_ids: dict[str, str] = {}
    public_nodes: list[dict[str, Any]] = []
    for node in nodes:
        internal_id = str(node.get("id", ""))
        try:
            public_id = codec.encode(uuid.UUID(internal_id))
        except (TypeError, ValueError):
            continue
        public_ids[internal_id] = public_id
        public_nodes.append(
            {
                "id": public_id,
                "label": str(node.get("label") or "[redacted]"),
                "entity_type": str(node.get("entity_type") or "entity"),
                "mention_count": int(node.get("mention_count") or 0),
                "source_document_count": int(node.get("source_document_count") or 0),
                "metrics": _public_metrics(node.get("metrics")),
                "x": float(node.get("x") or 0.0),
                "y": float(node.get("y") or 0.0),
                "lod_rank": int(node.get("lod_rank") or 0),
            }
        )
    public_edges: list[dict[str, Any]] = []
    for edge in edges:
        source = public_ids.get(str(edge.get("source", "")))
        target = public_ids.get(str(edge.get("target", "")))
        if source is None or target is None:
            continue
        public_edges.append(
            {
                "id": f"edge-{len(public_edges)}",
                "source": source,
                "target": target,
                "relationship_type": str(edge.get("relationship_type") or "related_to"),
                "lod_rank": int(edge.get("lod_rank") or len(public_edges)),
                "source_community": int(edge.get("source_community") or 0),
                "target_community": int(edge.get("target_community") or 0),
                "intra_community": bool(edge.get("intra_community")),
            }
        )
    safe_window = {
        key: value
        for key, value in window_meta.items()
        if key not in {"center_entity_id", "center_entity_ids"}
    }
    centers = window_meta.get("center_entity_ids") or []
    if centers:
        safe_window["center_node_id"] = public_ids.get(str(centers[0]))
    return {
        "nodes": public_nodes,
        "edges": public_edges,
        "meta": {
            "total_entities": counts.entities,
            "total_relationships": counts.relationships,
            "returned_nodes": len(public_nodes),
            "returned_edges": len(public_edges),
            "communities_detected": counts.communities,
            "type_counts": type_counts,
            "relationship_type_counts": relationship_type_counts,
            "graph_window": safe_window,
        },
    }


def _public_metrics(value: object) -> dict[str, int | float]:
    metrics = value if isinstance(value, dict) else {}
    return {
        "degree": int(metrics.get("degree") or 0),
        "pagerank": float(metrics.get("pagerank") or 0.0),
        "betweenness": float(metrics.get("betweenness") or 0.0),
        "community": int(metrics.get("community") or 0),
    }


__all__ = ["public_window_payload"]
