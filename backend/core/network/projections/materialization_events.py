"""Transactional resume marker for network graph materialization events."""

from __future__ import annotations

from typing import Any

from backend.models.workspaces.network_graph_projections import NetworkGraphProjection

GRAPH_MATERIALIZATION_EVENT_SIGNATURE_KEY = "materialization_event_graph_signature"


def materialization_event_is_recorded(
    projection: NetworkGraphProjection,
    signature: str,
) -> bool:
    """Read the O(1) marker committed with the projection and event."""
    return (projection.metadata_json or {}).get(
        GRAPH_MATERIALIZATION_EVENT_SIGNATURE_KEY
    ) == signature


def mark_materialization_event_recorded(
    projection: NetworkGraphProjection,
    signature: str,
) -> None:
    metadata: dict[str, Any] = dict(projection.metadata_json or {})
    metadata[GRAPH_MATERIALIZATION_EVENT_SIGNATURE_KEY] = signature
    projection.metadata_json = metadata


__all__ = [
    "GRAPH_MATERIALIZATION_EVENT_SIGNATURE_KEY",
    "mark_materialization_event_recorded",
    "materialization_event_is_recorded",
]
