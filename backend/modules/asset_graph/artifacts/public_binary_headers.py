"""Allowlisted public packed-graph header construction."""

from __future__ import annotations

import hashlib
from typing import Any

from backend.core.network.projections.gated_counts import GatedProjectionCounts
from backend.models.assets.embed_tokens import AssetEmbedToken
from backend.models.workspaces.network_graph_projections import NetworkGraphProjection

_PUBLIC_HEADER_KEYS = frozenset(
    {
        "arrays",
        "bounds",
        "community_count",
        "coordinate_space",
        "edge_count",
        "entity_types",
        "format",
        "graph_window",
        "interaction_ready",
        "layout_algorithm",
        "metric_max",
        "node_count",
        "node_id_encoding",
        "node_labels",
        "relationship_type_counts",
        "relationship_types",
        "render_mode",
        "total_edge_count",
        "total_node_count",
        "type_counts",
    }
)


def public_graph_header(
    source: dict[str, Any],
    *,
    token: AssetEmbedToken,
    projection: NetworkGraphProjection,
    counts: GatedProjectionCounts,
) -> dict[str, Any]:
    """Build the redacted, token-specific header for either public mode."""

    header = {key: value for key, value in source.items() if key in _PUBLIC_HEADER_KEYS}
    source_node_count = int(header.get("node_count") or 0)
    source_edge_count = int(header.get("edge_count") or 0)
    header["projection_id"] = "public"
    header["graph_signature"] = hashlib.sha256(
        f"{token.token_hash}:{projection.graph_signature}".encode()
    ).hexdigest()
    for key, gated in (
        ("node_count", counts.entities),
        ("total_node_count", counts.entities),
        ("edge_count", counts.relationships),
        ("total_edge_count", counts.relationships),
        ("community_count", counts.communities),
    ):
        if key in header:
            header[key] = gated
    graph_window = header.get("graph_window")
    if isinstance(graph_window, dict):
        graph_window = dict(graph_window)
        graph_window["has_more_nodes"] = counts.entities > source_node_count
        graph_window["has_more_edges"] = counts.relationships > source_edge_count
        header["graph_window"] = graph_window
    return header


__all__ = ["public_graph_header"]
