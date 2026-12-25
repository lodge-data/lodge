"""Cache orchestration for complete relational graph artifacts."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, cast

from backend.core.network.projections.binary.builders_full_streaming import (
    build_network_graph_binary_artifact_stream,
)
from backend.core.network.projections.binary.builders_full_variants import (
    build_network_graph_binary_artifact_variant_stream,
)
from backend.core.network.projections.binary.cache_metadata import (
    put_blob_with_rollback_cleanup,
)
from backend.core.network.projections.binary.constants import (
    _COLOR_ARTIFACT_METADATA_MAX_ENTRIES,
    NETWORK_GRAPH_BINARY_COLOR_METADATA_KEY,
    NETWORK_GRAPH_BINARY_CONTENT_TYPE,
    NETWORK_GRAPH_BINARY_METADATA_KEY,
    NETWORK_GRAPH_BINARY_SLIM_METADATA_KEY,
)
from backend.core.network.projections.binary.exclusion import (
    ArtifactExclusion,
    artifact_exclusion_fields,
    projection_artifact_exclusion,
)
from backend.core.network.projections.binary.keys import _color_artifact_cache_key
from backend.core.network.projections.binary.matching import _artifact_matches_projection
from backend.core.network.projections.binary.property_revision import (
    PROPERTY_REVISION_KEY,
    property_revision,
)
from backend.models.workspaces.network_graph_projections import NetworkGraphProjection
from backend.modules.asset_graph.runtime.deadline import GraphExecutionDeadline
from backend.modules.object_storage.base import ObjectNotFoundError, ObjectStorageBackend
from backend.modules.object_storage.factory import get_object_storage


def _full_artifact_metadata_key(include_labels: bool) -> str:
    return (
        NETWORK_GRAPH_BINARY_METADATA_KEY
        if include_labels
        else NETWORK_GRAPH_BINARY_SLIM_METADATA_KEY
    )


def _stored_full_artifact(
    projection: NetworkGraphProjection,
    *,
    include_labels: bool,
    color_property: str | None,
) -> Any:
    """Return the metadata entry selected by a full-artifact request."""
    metadata = dict(projection.metadata_json or {})
    if color_property is None:
        return metadata.get(_full_artifact_metadata_key(include_labels))
    colors = dict(metadata.get(NETWORK_GRAPH_BINARY_COLOR_METADATA_KEY) or {})
    return colors.get(
        _color_artifact_cache_key(
            include_labels=include_labels,
            color_property=color_property,
        )
    )


def ensure_network_graph_binary_artifact(
    session,
    *,
    projection: NetworkGraphProjection,
    include_labels: bool = True,
    color_property: str | None = None,
    exclusion: ArtifactExclusion | None = None,
    return_data: bool = True,
    progress_callback: Callable[..., None] | None = None,
    max_color_entries: int = _COLOR_ARTIFACT_METADATA_MAX_ENTRIES,
    storage: ObjectStorageBackend | None = None,
    deadline: GraphExecutionDeadline | None = None,
) -> tuple[bytes, dict[str, Any]]:
    """Return a fresh complete artifact, streaming its worker-side build."""
    if deadline is not None:
        deadline.check()
    if exclusion is None:
        exclusion = projection_artifact_exclusion(session, projection=projection)
    artifact = _stored_full_artifact(
        projection,
        include_labels=include_labels,
        color_property=color_property,
    )
    storage = storage or get_object_storage()
    if _artifact_matches_projection(
        artifact,
        projection,
        exclusion=exclusion,
        include_labels=include_labels,
        color_property=color_property,
    ):
        artifact_dict = cast(dict[str, Any], artifact)
        try:
            if deadline is not None:
                deadline.check()
            if return_data:
                cached_data = storage.get(artifact_dict["blob_key"])
                if deadline is not None:
                    deadline.check()
                return cached_data, artifact_dict
            storage.stored_size(artifact_dict["blob_key"])
            if deadline is not None:
                deadline.check()
            return b"", artifact_dict
        except ObjectNotFoundError:
            pass

    streamed = (
        build_network_graph_binary_artifact_variant_stream(
            session,
            projection=projection,
            include_labels=include_labels,
            color_property=color_property,
            progress_callback=progress_callback,
        )
        if include_labels or color_property is not None
        else build_network_graph_binary_artifact_stream(
            session,
            projection=projection,
            progress_callback=progress_callback,
        )
    )
    artifact = streamed.artifact
    data: bytes = b""
    try:
        with streamed.open() as payload:
            put_blob_with_rollback_cleanup(
                session,
                storage,
                artifact["blob_key"],
                payload,
                content_type=NETWORK_GRAPH_BINARY_CONTENT_TYPE,
                deadline=deadline,
            )
        if return_data:
            data = streamed.read()
    finally:
        streamed.cleanup()
    artifact.update(artifact_exclusion_fields(exclusion))
    if color_property is not None:
        artifact[PROPERTY_REVISION_KEY] = property_revision(projection)
    if deadline is not None:
        deadline.check()
    from backend.core.network.projections.binary import cache

    if color_property is None:
        cache._store_artifact_metadata(
            session,
            projection=projection,
            metadata_key=_full_artifact_metadata_key(include_labels),
            artifact=artifact,
            storage=storage,
        )
        return data, artifact
    artifact = cache._store_keyed_artifact_metadata(
        session,
        projection=projection,
        block_key=NETWORK_GRAPH_BINARY_COLOR_METADATA_KEY,
        entry_key=_color_artifact_cache_key(
            include_labels=include_labels,
            color_property=color_property,
        ),
        artifact=artifact,
        storage=storage,
        max_entries=max_color_entries,
    )
    return data, artifact


__all__ = [
    "_full_artifact_metadata_key",
    "_stored_full_artifact",
    "ensure_network_graph_binary_artifact",
]
