"""Storage-backed cache orchestration for packed binary render artifacts.

Three properties this module owns, all of which geography forced into the
open.

*Identity.* A window artifact is keyed on the request that produced it. For a
geographic window that includes the viewport, because a geographic window IS
a viewport read; see ``keys.py``.

*Boundedness.* Relational windows come from a handful of prewarm budgets, so
the metadata dict holding them was effectively fixed-size. Viewport-keyed
entries are not, and neither are colour-property-keyed ones, and those dicts
live in a JSONB column read and rewritten on every graph GET, so each is
capped and the oldest entry is evicted with its blob.

*No orphans, no lost updates.* Replacing an artifact deletes the blob it
superseded -- after the commit that replaced it, never inside the lock window
-- and every metadata mutation re-reads the row under a lock first.
Without the lock a relational and a geographic pane over one project do
read-modify-write on the same JSONB column and each silently drops the
other's artifact -- which is exactly the two-pane case the feature exists to
support.
"""

from __future__ import annotations

import time
from typing import Any, Callable, cast

from sqlmodel import Session, col, select

from backend.core.network.projections.binary.builders_aux_streaming import (
    build_network_graph_binary_ids_artifact_stream,
    build_network_graph_binary_overview_artifact_stream,
)
from backend.core.network.projections.binary.builders_window import (
    build_network_graph_binary_window,
)
from backend.core.network.projections.binary.cache_full import (
    _stored_full_artifact,
)
from backend.core.network.projections.binary.cache_full import (
    ensure_network_graph_binary_artifact as _ensure_network_graph_binary_artifact,
)
from backend.core.network.projections.binary.cache_metadata import (
    delete_superseded_blobs_after_commit as _delete_superseded_blobs_after_commit,
)
from backend.core.network.projections.binary.cache_metadata import (
    evict_metadata_overflow as _evict_metadata_overflow,
)
from backend.core.network.projections.binary.cache_metadata import (
    live_blob_keys as _live_blob_keys,
)
from backend.core.network.projections.binary.cache_metadata import (
    put_blob_with_rollback_cleanup as _put_blob_with_rollback_cleanup,
)
from backend.core.network.projections.binary.cache_metadata import (
    update_projection_binary_metadata as _update_projection_binary_metadata,
)
from backend.core.network.projections.binary.constants import (
    _COLOR_ARTIFACT_METADATA_MAX_ENTRIES,
    _WINDOW_METADATA_MAX_ENTRIES,
    _WINDOW_PAYLOAD_MEMORY_CACHE,
    NETWORK_GRAPH_BINARY_CONTENT_TYPE,
    NETWORK_GRAPH_BINARY_IDS_METADATA_KEY,
    NETWORK_GRAPH_BINARY_OVERVIEW_METADATA_KEY,
    NETWORK_GRAPH_BINARY_WINDOW_METADATA_KEY,
)
from backend.core.network.projections.binary.exclusion import (
    ArtifactExclusion,
    artifact_exclusion_fields,
    projection_artifact_exclusion,
)
from backend.core.network.projections.binary.keys import (
    _remember_window_payload,
    _window_artifact_cache_key,
    _window_memory_cache_key,
)
from backend.core.network.projections.binary.matching import (
    _artifact_matches_projection,
    _ids_artifact_matches_projection,
    _overview_artifact_matches_projection,
    _window_artifact_matches_projection,
)
from backend.core.network.projections.binary.property_revision import (
    PROPERTY_REVISION_KEY,
    property_revision,
)
from backend.core.network.projections.binary.window_filters import GeoWindowFilters
from backend.core.network.projections.binary.window_metadata import (
    get_network_graph_binary_window_artifact_metadata as get_network_graph_binary_window_artifact_metadata,  # noqa: E501
)
from backend.core.network.projections.binary.window_metadata import (
    latest_serviceable_window_artifact as latest_serviceable_window_artifact,
)
from backend.core.network.projections.geo_placement import refresh_geo_placement_for_read
from backend.core.network.projections.windows.space import (
    SPACE_LNGLAT,
    SPACE_PROJECTION,
    Space,
)
from backend.models.workspaces.network_graph_projections import NetworkGraphProjection
from backend.modules.object_storage.base import ObjectNotFoundError, ObjectStorageBackend
from backend.modules.object_storage.factory import get_object_storage


def ensure_network_graph_binary_artifact(*args, **kwargs):
    """Compatibility wrapper for complete-artifact cache orchestration."""
    kwargs.setdefault("max_color_entries", _COLOR_ARTIFACT_METADATA_MAX_ENTRIES)
    kwargs.setdefault("storage", get_object_storage())
    return _ensure_network_graph_binary_artifact(*args, **kwargs)


def get_network_graph_binary_artifact_metadata(
    projection: NetworkGraphProjection,
    *,
    exclusion: ArtifactExclusion,
    include_labels: bool = True,
    color_property: str | None = None,
) -> dict[str, Any] | None:
    """Return current packed artifact metadata without reading the blob."""

    artifact = _stored_full_artifact(
        projection,
        include_labels=include_labels,
        color_property=color_property,
    )
    if not _artifact_matches_projection(
        artifact,
        projection,
        exclusion=exclusion,
        include_labels=include_labels,
        color_property=color_property,
    ):
        return None
    return cast(dict[str, Any], artifact)


def ensure_network_graph_binary_overview_artifact(
    session: Session,
    *,
    projection: NetworkGraphProjection,
    exclusion: ArtifactExclusion | None = None,
    return_data: bool = True,
    progress_callback: Callable[..., None] | None = None,
) -> tuple[bytes, dict[str, Any]]:
    """Return the render-only full graph artifact used for first paint."""

    if exclusion is None:
        exclusion = projection_artifact_exclusion(session, projection=projection)
    metadata = dict(projection.metadata_json or {})
    artifact = metadata.get(NETWORK_GRAPH_BINARY_OVERVIEW_METADATA_KEY)
    storage = get_object_storage()
    if _overview_artifact_matches_projection(artifact, projection, exclusion=exclusion):
        artifact_dict = cast(dict[str, Any], artifact)
        try:
            return (storage.get(artifact_dict["blob_key"]) if return_data else b""), artifact_dict
        except ObjectNotFoundError:
            pass

    streamed = build_network_graph_binary_overview_artifact_stream(
        session, projection=projection, progress_callback=progress_callback
    )
    artifact = streamed.artifact
    artifact.update(artifact_exclusion_fields(exclusion))
    try:
        with streamed.open() as payload:
            _put_blob_with_rollback_cleanup(
                session,
                storage,
                artifact["blob_key"],
                payload,
                content_type=NETWORK_GRAPH_BINARY_CONTENT_TYPE,
            )
        data = streamed.read() if return_data else b""
    finally:
        streamed.cleanup()
    _store_artifact_metadata(
        session,
        projection=projection,
        metadata_key=NETWORK_GRAPH_BINARY_OVERVIEW_METADATA_KEY,
        artifact=artifact,
        storage=storage,
    )
    return data, artifact


def get_network_graph_binary_overview_artifact_metadata(
    projection: NetworkGraphProjection,
    *,
    exclusion: ArtifactExclusion,
) -> dict[str, Any] | None:
    """Return current first-paint artifact metadata without reading the blob."""

    metadata = dict(projection.metadata_json or {})
    artifact = metadata.get(NETWORK_GRAPH_BINARY_OVERVIEW_METADATA_KEY)
    if not _overview_artifact_matches_projection(artifact, projection, exclusion=exclusion):
        return None
    return cast(dict[str, Any], artifact)


def ensure_network_graph_binary_ids_artifact(
    session: Session,
    *,
    projection: NetworkGraphProjection,
    exclusion: ArtifactExclusion | None = None,
    return_data: bool = True,
    progress_callback: Callable[..., None] | None = None,
) -> tuple[bytes, dict[str, Any]]:
    """Return the UUID-only artifact that makes overview nodes interactive."""

    if exclusion is None:
        exclusion = projection_artifact_exclusion(session, projection=projection)
    metadata = dict(projection.metadata_json or {})
    artifact = metadata.get(NETWORK_GRAPH_BINARY_IDS_METADATA_KEY)
    storage = get_object_storage()
    if _ids_artifact_matches_projection(artifact, projection, exclusion=exclusion):
        artifact_dict = cast(dict[str, Any], artifact)
        try:
            return (storage.get(artifact_dict["blob_key"]) if return_data else b""), artifact_dict
        except ObjectNotFoundError:
            pass

    streamed = build_network_graph_binary_ids_artifact_stream(
        session, projection=projection, progress_callback=progress_callback
    )
    artifact = streamed.artifact
    artifact.update(artifact_exclusion_fields(exclusion))
    try:
        with streamed.open() as payload:
            _put_blob_with_rollback_cleanup(
                session,
                storage,
                artifact["blob_key"],
                payload,
                content_type=NETWORK_GRAPH_BINARY_CONTENT_TYPE,
            )
        data = streamed.read() if return_data else b""
    finally:
        streamed.cleanup()
    _store_artifact_metadata(
        session,
        projection=projection,
        metadata_key=NETWORK_GRAPH_BINARY_IDS_METADATA_KEY,
        artifact=artifact,
        storage=storage,
    )
    return data, artifact


def get_network_graph_binary_ids_artifact_metadata(
    projection: NetworkGraphProjection,
    *,
    exclusion: ArtifactExclusion,
) -> dict[str, Any] | None:
    metadata = dict(projection.metadata_json or {})
    artifact = metadata.get(NETWORK_GRAPH_BINARY_IDS_METADATA_KEY)
    if not _ids_artifact_matches_projection(artifact, projection, exclusion=exclusion):
        return None
    return cast(dict[str, Any], artifact)


def ensure_network_graph_binary_window_artifact(
    session: Session,
    *,
    projection: NetworkGraphProjection,
    exclusion: ArtifactExclusion | None = None,
    max_nodes: int,
    max_edges: int,
    include_labels: bool = False,
    space: Space = SPACE_PROJECTION,
    bbox: tuple[float, float, float, float] | None = None,
    color_property: str | None = None,
    filters: GeoWindowFilters | None = None,
    return_data: bool = True,
    refresh_placement: bool = True,
) -> tuple[bytes, dict[str, Any]]:
    """Return a cached window binary artifact for fast first paint.

    ``return_data=False`` is for a prewarm that only needs the artifact to
    exist: a hit then costs no blob download and pins nothing in the process
    payload cache.

    ``space`` and ``bbox`` go straight to ``build_network_graph_binary_window``,
    which owns the choice of builder. Geography does have its own builder --
    it is node-first over a bounding box, and the relational window has no
    bounding box at all -- but selecting it a second time here would be a
    second dispatch to keep in agreement with the first.

    A GEOGRAPHIC read repairs stale placement first, and that call is the only
    thing that makes a placement-version bump mean anything. Placement is
    otherwise re-applied only by the materializer, which is gated on the GRAPH
    revision -- so a change that moves the placement signature and nothing else
    (a corrected coordinate, a filled elevation, a bumped
    ``NETWORK_GRAPH_GEO_PLACEMENT_VERSION``) left the projection carrying the
    old coordinates until something unrelated happened to force a rebuild.
    Measured: after both elevation migrations and a full re-materialization,
    ``geo_placement_version`` stayed 1 and ``geo_z`` was NULL on all 264 nodes
    while the sidecar held 253 elevations.

    It goes HERE, above the cache lookups, because the artifact keys and the
    artifact's own validity both carry ``geo_placement_signature``: repairing
    after reading them would serve a cached artifact packed from coordinates
    this call just replaced.

    WHAT IT COSTS A READER, and why it is bounded. The check is one indexed
    aggregate and takes no lock when the placement is current, which is every
    request but the first after a change. When it is NOT current the pass runs
    here only while the projection is small enough --
    ``MAX_INLINE_GEO_PLACEMENT_NODES``, derived there from a measurement -- and
    is handed to the worker above that. A reader waiting a few hundred
    milliseconds once is a fair price for a map that is right; a reader holding
    the projection lock for seventeen seconds while every other reader queues
    behind it is not, and at 200k nodes that is what the same pass costs.
    """

    # ``refresh_placement=False`` is the materializer's prewarm: it applied
    # placement moments earlier, and repairing here only took the projection
    # lock again and held it across every artifact the prewarm built.
    if space == SPACE_LNGLAT and refresh_placement:
        refresh_geo_placement_for_read(session, projection=projection)

    if exclusion is None:
        exclusion = projection_artifact_exclusion(session, projection=projection)
    metadata = dict(projection.metadata_json or {})
    windows = dict(metadata.get(NETWORK_GRAPH_BINARY_WINDOW_METADATA_KEY) or {})
    window_key = _window_artifact_cache_key(
        max_nodes=max_nodes,
        max_edges=max_edges,
        include_labels=include_labels,
        space=space,
        bbox=bbox,
        color_property=color_property,
        filters=filters,
    )
    memory_key = _window_memory_cache_key(
        projection,
        exclusion_token=exclusion.token,
        max_nodes=max_nodes,
        max_edges=max_edges,
        include_labels=include_labels,
        space=space,
        bbox=bbox,
        color_property=color_property,
        filters=filters,
    )
    cached_memory = _WINDOW_PAYLOAD_MEMORY_CACHE.get(memory_key)
    artifact = windows.get(window_key)
    storage = get_object_storage()
    if _window_artifact_matches_projection(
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
        artifact_dict = cast(dict[str, Any], artifact)
        if return_data and cached_memory is not None:
            return cached_memory
        if not return_data:
            if storage.exists(artifact_dict["blob_key"]):
                return b"", artifact_dict
        else:
            try:
                data = storage.get(artifact_dict["blob_key"])
                _remember_window_payload(memory_key, data, artifact_dict)
                return data, artifact_dict
            except ObjectNotFoundError:
                pass

    data, artifact = build_network_graph_binary_window(
        session,
        projection=projection,
        max_nodes=max_nodes,
        max_edges=max_edges,
        include_labels=include_labels,
        space=space,
        bbox=bbox,
        color_property=color_property,
        filters=filters,
    )
    artifact.update(artifact_exclusion_fields(exclusion))
    if color_property is not None or (filters and filters.prop):
        artifact[PROPERTY_REVISION_KEY] = property_revision(projection)
    _put_blob_with_rollback_cleanup(
        session,
        storage,
        artifact["blob_key"],
        data,
        content_type=NETWORK_GRAPH_BINARY_CONTENT_TYPE,
    )
    artifact = _store_keyed_artifact_metadata(
        session,
        projection=projection,
        block_key=NETWORK_GRAPH_BINARY_WINDOW_METADATA_KEY,
        entry_key=window_key,
        artifact=artifact,
        storage=storage,
        max_entries=_WINDOW_METADATA_MAX_ENTRIES,
    )
    if not return_data:
        return b"", artifact
    _remember_window_payload(memory_key, data, artifact)
    return data, artifact


def _locked_metadata(session: Session, *, projection: NetworkGraphProjection) -> dict[str, Any]:
    """Re-read ``metadata_json`` under a row lock, bypassing the identity map.

    The artifact block is read-modify-written by every ``ensure_*`` above. Two
    of them running concurrently over one projection -- a relational pane and
    a geographic pane, which is the point of the feature -- would each write a
    dict built from a snapshot taken before the other's write, and one
    artifact would vanish while its blob stayed behind. The lock is on the row
    these functions already UPDATE, so it adds no new contention; it moves the
    lock earlier, to cover the read it has to protect.
    """

    stored = session.execute(
        select(col(NetworkGraphProjection.metadata_json))
        .where(col(NetworkGraphProjection.id) == projection.id)
        .with_for_update()
    ).scalar_one_or_none()
    return dict(stored or {})


def _store_artifact_metadata(
    session: Session,
    *,
    projection: NetworkGraphProjection,
    metadata_key: str,
    artifact: dict[str, Any],
    storage: ObjectStorageBackend,
) -> None:
    metadata = _locked_metadata(session, projection=projection)
    superseded = metadata.get(metadata_key)
    metadata = {**metadata, metadata_key: artifact}
    _update_projection_binary_metadata(session, projection=projection, metadata=metadata)
    _delete_superseded_blobs_after_commit(
        session,
        storage,
        [superseded],
        keep=_live_blob_keys(metadata),
    )


def _store_keyed_artifact_metadata(
    session: Session,
    *,
    projection: NetworkGraphProjection,
    block_key: str,
    entry_key: str,
    artifact: dict[str, Any],
    storage: ObjectStorageBackend,
    max_entries: int,
) -> dict[str, Any]:
    """Write one entry into a capped nested artifact block.

    Two blocks use this: viewport windows, which multiply with the boxes a
    camera visits, and colour-carrying full artifacts, which multiply with the
    ontology's vocabulary. Both are keyed by request rather than by projection,
    so both need the same cap, the same oldest-first eviction and the same
    blob deletion, and having one copy of that is what keeps a second unbounded
    JSONB block from being written by the next feature that needs one.
    """

    metadata = _locked_metadata(session, projection=projection)
    if (artifact.get("color_property_key") is not None or PROPERTY_REVISION_KEY in artifact) and (
        artifact.get(PROPERTY_REVISION_KEY) != str(metadata.get(PROPERTY_REVISION_KEY) or "initial")
    ):
        raise ValueError("graph properties changed while packing; retry the artifact request")
    entries = dict(metadata.get(block_key) or {})
    superseded: list[Any] = [entries.get(entry_key)]
    # Recency is stamped rather than inferred from dict order: jsonb does not
    # preserve insertion order, so the round trip through the column would
    # scramble which entry is oldest.
    stamped = {**artifact, "cached_at": time.time()}
    entries[entry_key] = stamped
    superseded.extend(_evict_metadata_overflow(entries, max_entries=max_entries))
    metadata = {**metadata, block_key: entries}
    _update_projection_binary_metadata(session, projection=projection, metadata=metadata)
    _delete_superseded_blobs_after_commit(
        session,
        storage,
        superseded,
        keep=_live_blob_keys(metadata),
    )
    return stamped
