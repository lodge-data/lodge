"""Bounded metadata lookups for current and explicitly stale binary windows."""

from __future__ import annotations

from typing import Any, cast

from backend.core.network.projections.binary.constants import (
    NETWORK_GRAPH_BINARY_WINDOW_METADATA_KEY,
)
from backend.core.network.projections.binary.exclusion import ArtifactExclusion
from backend.core.network.projections.binary.keys import _window_artifact_cache_key
from backend.core.network.projections.binary.matching import (
    _window_artifact_matches_projection,
    window_artifact_describes_same_view,
)
from backend.core.network.projections.binary.window_filters import GeoWindowFilters
from backend.core.network.projections.windows.space import SPACE_PROJECTION, Space
from backend.models.workspaces.network_graph_projections import NetworkGraphProjection


def get_network_graph_binary_window_artifact_metadata(
    projection: NetworkGraphProjection,
    *,
    exclusion: ArtifactExclusion,
    max_nodes: int,
    max_edges: int,
    include_labels: bool = False,
    space: Space = SPACE_PROJECTION,
    bbox: tuple[float, float, float, float] | None = None,
    color_property: str | None = None,
    filters: GeoWindowFilters | None = None,
) -> dict[str, Any] | None:
    metadata = dict(projection.metadata_json or {})
    windows = dict(metadata.get(NETWORK_GRAPH_BINARY_WINDOW_METADATA_KEY) or {})
    artifact = windows.get(
        _window_artifact_cache_key(
            max_nodes=max_nodes,
            max_edges=max_edges,
            include_labels=include_labels,
            space=space,
            bbox=bbox,
            color_property=color_property,
            filters=filters,
        )
    )
    if not _window_artifact_matches_projection(
        artifact,
        projection,
        exclusion=exclusion,
        max_nodes=max_nodes,
        max_edges=max_edges,
        include_labels=include_labels,
        space=space,
        bbox=bbox,
        color_property=color_property,
        filters=filters,
    ):
        return None
    return cast(dict[str, Any], artifact)


def latest_serviceable_window_artifact(
    projection: NetworkGraphProjection,
    *,
    exclusion: ArtifactExclusion,
    include_labels: bool = False,
    space: Space = SPACE_PROJECTION,
    bbox: tuple[float, float, float, float] | None = None,
    color_property: str | None = None,
    filters: GeoWindowFilters | None = None,
) -> dict[str, Any] | None:
    """The newest artifact of THIS view, whatever freshness identity it holds.

    The exact-key lookup above answers "is there a current artifact for this
    request". On a project that re-materializes on a schedule the answer is
    almost always no, because both rotating identities move faster than a
    viewport can be built and fetched -- and the node budget is clamped to the
    live node count, so the cache key itself moves with every ingested entity.
    The pane then polls forever against work that IS being done: the builds
    succeed in under a second, and each one is invalidated before the next
    poll can collect it.

    So this asks the weaker question the operator actually cares about --
    "have we ever packed this exact view" -- and scans for the most recent
    answer rather than addressing one key. Deliberately NOT a fallback in the
    fresh path: the caller has already established that it is serving a stale
    projection and says so in the response headers. Identity is still exact,
    including the open-population token; only currency is waived.
    """

    windows = (projection.metadata_json or {}).get(NETWORK_GRAPH_BINARY_WINDOW_METADATA_KEY) or {}
    best: dict[str, Any] | None = None
    for candidate in windows.values():
        if not window_artifact_describes_same_view(
            candidate,
            projection,
            exclusion=exclusion,
            include_labels=include_labels,
            space=space,
            bbox=bbox,
            color_property=color_property,
            filters=filters,
        ):
            continue
        if best is None or _cached_at(candidate) > _cached_at(best):
            best = cast(dict[str, Any], candidate)
    return best


def _cached_at(artifact: dict[str, Any]) -> float:
    value = artifact.get("cached_at")
    return float(value) if isinstance(value, (int, float)) else 0.0
