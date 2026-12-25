"""Blob storage keys and in-process cache keys for binary render artifacts.

Every key here is space-aware, and the relational space contributes the EMPTY
token everywhere. That is not cosmetic: relational keys are already written
into ``network_graph_projections.metadata_json`` and into object storage
across the fleet, and a key that shifts by one character orphans a warm
artifact and its blob. A ``space="projection"`` key built through these
helpers is byte-identical to the key that shipped before geography existed;
only the geographic space adds tokens.

The bounding box is part of window identity for the same reason the node
budget is. A geographic window is a viewport read: without the bbox token,
panning from Huntsville to Seattle finds the Huntsville artifact under the
Seattle request's key, every freshness predicate matches, and the pane draws
Alabama facilities over Washington.

The colour property is part of identity for exactly the same reason, and it
contributes the EMPTY token when a request did not name one. An artifact
coloured by ``tier`` packs an array an uncoloured artifact does not have, and
an artifact coloured by ``segment`` packs different values in it; served under
a shared key, either one is a map whose legend describes some other question.
"""

from __future__ import annotations

import hashlib
from typing import Any

from backend.core.network.projections.binary.constants import (
    _WINDOW_MEMORY_CACHE_MAX_ITEMS,
    _WINDOW_PAYLOAD_MEMORY_CACHE,
    NETWORK_GRAPH_BINARY_FORMAT,
)
from backend.core.network.projections.binary.property_revision import property_revision
from backend.core.network.projections.binary.window_filters import GeoWindowFilters
from backend.core.network.projections.windows.space import (
    SPACE_LNGLAT,
    SPACE_PROJECTION,
    Space,
    geo_bbox_token,
    space_token,
    window_space_suffix,
)
from backend.models.workspaces.network_graph_projections import NetworkGraphProjection


def _key_space_prefix(space: Space) -> str:
    """Blob-path segment for a space; empty for the relational space."""

    token = space_token(space)
    return f"{token}-" if token else ""


def _key_color_prefix(color_property: str | None) -> str:
    """Blob-path segment for a colour property; empty when none was named.

    Hashed rather than interpolated for the same reason the viewport token is:
    a property name is operator-authored text (spaces, slashes, non-ASCII) and
    a blob key is a path segment.
    """

    if color_property is None:
        return ""
    digest = hashlib.sha256(color_property.encode("utf-8")).hexdigest()
    return f"color-{digest[:12]}-"


def _color_cache_key_suffix(color_property: str | None) -> str:
    """Metadata/in-process key segment; empty when no property was named.

    These keys are dict keys rather than path segments, so the name is carried
    literally: a stored ``binary_render_colors`` block that reads
    ``labels:tier`` says what it holds without a lookup table.
    """

    return "" if color_property is None else f":color={color_property}"


def _artifact_key(
    projection: NetworkGraphProjection,
    sha256: str,
    *,
    space: Space = SPACE_PROJECTION,
    color_property: str | None = None,
) -> str:
    tenant_token = str(projection.tenant_id) if projection.tenant_id else "global"
    return (
        "network-graph-projections/"
        f"{tenant_token}/{projection.project_id}/{projection.id}/"
        f"{_key_space_prefix(space)}{_key_color_prefix(color_property)}"
        f"{NETWORK_GRAPH_BINARY_FORMAT}-{sha256[:16]}.bin"
    )


def _color_artifact_cache_key(
    *,
    include_labels: bool,
    color_property: str,
) -> str:
    """Entry key for one full-projection artifact inside the colour block."""

    label_token = "labels" if include_labels else "slim"
    return f"{label_token}{_color_cache_key_suffix(color_property)}"


def _overview_artifact_key(
    projection: NetworkGraphProjection,
    sha256: str,
    *,
    space: Space = SPACE_PROJECTION,
) -> str:
    tenant_token = str(projection.tenant_id) if projection.tenant_id else "global"
    return (
        "network-graph-projections/"
        f"{tenant_token}/{projection.project_id}/{projection.id}/"
        f"overview-{_key_space_prefix(space)}{NETWORK_GRAPH_BINARY_FORMAT}-{sha256[:16]}.bin"
    )


def _ids_artifact_key(
    projection: NetworkGraphProjection,
    sha256: str,
    *,
    space: Space = SPACE_PROJECTION,
) -> str:
    tenant_token = str(projection.tenant_id) if projection.tenant_id else "global"
    return (
        "network-graph-projections/"
        f"{tenant_token}/{projection.project_id}/{projection.id}/"
        f"ids-{_key_space_prefix(space)}{NETWORK_GRAPH_BINARY_FORMAT}-{sha256[:16]}.bin"
    )


def window_budget_for_projection(
    projection: NetworkGraphProjection,
    *,
    max_nodes: int,
    max_edges: int,
) -> tuple[int, int]:
    """Clamp a requested window budget to what the projection can fill.

    The budget is part of the artifact key. Left unclamped, a two-node
    projection admits a hundred thousand distinct node budgets, each a
    guaranteed miss, each a build and a blob. Clamped, every budget at or
    above the projection's size names the same artifact, which is also the
    one the materializer prewarmed.
    """

    return (
        max(1, min(max_nodes, projection.node_count)),
        max(1, min(max_edges, projection.edge_count)),
    )


def _window_artifact_cache_key(
    *,
    max_nodes: int,
    max_edges: int,
    include_labels: bool,
    space: Space = SPACE_PROJECTION,
    bbox: tuple[float, float, float, float] | None = None,
    color_property: str | None = None,
    filters: GeoWindowFilters | None = None,
) -> str:
    label_token = "labels" if include_labels else "slim"
    # Filters change which rows are packed, so they join the key exactly like
    # the colour property does. The token is empty for the unfiltered case,
    # keeping those keys byte-identical to their pre-filter form.
    filters_token = filters.cache_token() if filters else ""
    return (
        f"{label_token}:{max_nodes}:{max_edges}"
        f"{window_space_suffix(space=space, bbox=bbox)}"
        f"{_color_cache_key_suffix(color_property)}"
        f"{filters_token}"
    )


def _geo_signature_token(
    projection: NetworkGraphProjection,
    *,
    space: Space,
) -> str:
    """Placement identity for a geographic key; empty in the relational space."""

    if space != SPACE_LNGLAT:
        return ""
    return projection.geo_placement_signature or "unplaced"


def _window_memory_cache_key(
    projection: NetworkGraphProjection,
    *,
    exclusion_token: str,
    max_nodes: int,
    max_edges: int,
    include_labels: bool,
    space: Space = SPACE_PROJECTION,
    bbox: tuple[float, float, float, float] | None = None,
    color_property: str | None = None,
    filters: GeoWindowFilters | None = None,
) -> str:
    """In-process payload key.

    Carries the binary format token, which the persisted keys get from the
    blob path but this one previously lacked entirely: a process that had
    served a v6 payload would keep handing it out after a format bump. It is
    also placement-aware, so correcting one facility's latitude does not
    replay the old bytes out of memory for the rest of the process lifetime.

    The colour property rides in through ``_window_artifact_cache_key``, which
    is the point of deriving this key from that one: this cache is the FIRST
    thing consulted, so a colour dimension missing here would replay the
    previous property's bytes no matter how correct every key below it was.
    """

    window_key = _window_artifact_cache_key(
        max_nodes=max_nodes,
        max_edges=max_edges,
        include_labels=include_labels,
        space=space,
        bbox=bbox,
        color_property=color_property,
        filters=filters,
    )
    revision_token = (
        property_revision(projection) + ":"
        if color_property is not None or (filters and filters.prop)
        else ""
    )
    return (
        f"{NETWORK_GRAPH_BINARY_FORMAT}:{projection.id}:{projection.graph_signature}:"
        # The open-population identity must ride the FIRST cache consulted for
        # the same reason placement does: classifying an entity changes
        # neither signature nor window key, and without this the process
        # would replay pre-classification bytes for its whole lifetime.
        f"{exclusion_token}:"
        f"{revision_token}"
        f"{_geo_signature_token(projection, space=space)}:{window_key}"
    )


def _remember_window_payload(
    key: str,
    payload: bytes,
    artifact: dict[str, Any],
) -> None:
    if len(_WINDOW_PAYLOAD_MEMORY_CACHE) >= _WINDOW_MEMORY_CACHE_MAX_ITEMS:
        oldest_key = next(iter(_WINDOW_PAYLOAD_MEMORY_CACHE))
        _WINDOW_PAYLOAD_MEMORY_CACHE.pop(oldest_key, None)
    _WINDOW_PAYLOAD_MEMORY_CACHE[key] = (payload, artifact)


def _window_artifact_key(
    projection: NetworkGraphProjection,
    sha256: str,
    *,
    max_nodes: int,
    max_edges: int,
    include_labels: bool,
    space: Space = SPACE_PROJECTION,
    bbox: tuple[float, float, float, float] | None = None,
    color_property: str | None = None,
    filters: GeoWindowFilters | None = None,
) -> str:
    tenant_token = str(projection.tenant_id) if projection.tenant_id else "global"
    label_token = "labels" if include_labels else "slim"
    if space == SPACE_PROJECTION and bbox is None:
        viewport_token = ""
    else:
        # Hashed rather than interpolated: the readable bbox token carries
        # commas, dots and minus signs, and a blob key is a path segment.
        viewport_digest = hashlib.sha256(geo_bbox_token(bbox).encode("utf-8")).hexdigest()
        viewport_token = f"{space_token(space) or SPACE_PROJECTION}-{viewport_digest[:12]}-"
    return (
        "network-graph-projections/"
        f"{tenant_token}/{projection.project_id}/{projection.id}/windows/"
        f"{label_token}-{max_nodes}-{max_edges}-{viewport_token}"
        f"{_key_color_prefix(color_property)}"
        f"{_key_filters_prefix(filters)}"
        f"{NETWORK_GRAPH_BINARY_FORMAT}-{sha256[:16]}.bin"
    )


def _key_filters_prefix(filters: GeoWindowFilters | None) -> str:
    """Blob-path fragment for the filter dimension; empty when unfiltered.

    The cache token starts with ``:`` (a key-segment separator elsewhere),
    which a blob path cannot carry, so it is re-shaped into the same
    ``token-`` form the colour prefix uses.
    """

    if not filters:
        return ""
    return f"{filters.cache_token().lstrip(':')}-"
