"""Cache-only helpers and bounded responses for network graph binaries."""

from __future__ import annotations

import gzip
import json
import logging
import time
import uuid

from fastapi import status

from backend.api.network.binary_delivery import StoredArtifactBody, stored_artifact_body
from backend.api.network.projection_state import (
    _network_projection_meta,
)
from backend.core.network.projections import (
    NETWORK_GRAPH_LAYOUT_ALGORITHM,
    load_network_graph_projection,
)
from backend.core.network.projections.binary import (
    NETWORK_GRAPH_BINARY_FORMAT,
    ensure_network_graph_binary_window_artifact,
    get_network_graph_binary_artifact_metadata,
    get_network_graph_binary_window_artifact_metadata,
)
from backend.core.network.projections.binary.build_control import inline_binary_work_fits
from backend.core.network.projections.binary.exclusion import projection_artifact_exclusion
from backend.core.network.projections.binary.requests import (
    artifact_request_metadata,
    enqueue_network_graph_artifact_request,
)
from backend.core.network.projections.binary.window_filters import GeoWindowFilters
from backend.core.network.projections.windows.space import SPACE_PROJECTION, Space
from backend.models.projects.projects import Project
from backend.modules.object_storage import ObjectNotFoundError
from backend.modules.object_storage.factory import get_object_storage
from backend.modules.ontology.active_revision_access import active_entity_graph_revision_id


def _artifact_body_if_present(
    artifact: dict | None,
    *,
    tenant_id: uuid.UUID | None = None,
) -> StoredArtifactBody | None:
    """Return a bounded storage reference only when metadata names a live blob."""
    if artifact is None:
        return None
    try:
        body = stored_artifact_body(artifact, tenant_id=tenant_id)
        storage = get_object_storage()
        # ``body.size`` is logical plaintext bytes. Encrypted backends report
        # physical ciphertext from ``stored_size``; the streaming delivery
        # verifies logical size after decryption, so this preflight is only a
        # live-object check and cannot reject valid encrypted artifacts.
        if storage.exists(body.key):
            return body
    except (ObjectNotFoundError, RuntimeError):
        return None
    return None


_BinaryBody = bytes | StoredArtifactBody
_PROJECTION_PREPARING_MESSAGE = "network binary graph projection is being prepared"
logger = logging.getLogger(__name__)

# How many window artifacts one project may pack inside HTTP requests per
# minute. A miss is keyed on the viewport, the filters and the colour property,
# all caller-chosen, so a reader can mint misses; each one is a build and a
# blob. Past the budget a miss takes the durable worker path instead. Fixed
# window in Redis, fail-open, the same shape as the basemap tile budget.
INLINE_WINDOW_BUILDS_PER_MINUTE = 60
_INLINE_BUILD_NAMESPACE = "lodge:network-binary:inline-builds"


def _consume_inline_build_token(project_id: uuid.UUID) -> bool:
    try:
        from backend.core.clients.redis import get_redis

        client = get_redis()
        minute = int(time.time() // 60)
        pipe = client.pipeline(transaction=False)
        pipe.incr(f"{_INLINE_BUILD_NAMESPACE}:{project_id}:{minute}")
        pipe.expire(f"{_INLINE_BUILD_NAMESPACE}:{project_id}:{minute}", 120)
        count = int(pipe.execute()[0])
    except Exception as exc:  # noqa: BLE001 - a Redis outage must not break the pane
        logger.warning("inline window build budget unavailable: %s; admitting", exc)
        return True
    return count <= INLINE_WINDOW_BUILDS_PER_MINUTE


def _window_miss_builds_inline(project_id: uuid.UUID, projection) -> bool:
    """A miss on a small projection is an answer, not a job -- within budget.

    Above the size bound a full-size window is the largest blob a read can
    produce and an HTTP timeout is not a retry policy, so packing stays
    worker work; the same is true for a project that has already spent its
    minute of inline builds.
    """

    return inline_binary_work_fits(projection) and _consume_inline_build_token(project_id)


def _binary_window_preparing_response_if_worker_active(
    session,
    *,
    project: Project,
    projection,
    projection_status: str,
    current_signature: str | None,
    caller_capabilities: frozenset[str],
    max_nodes: int,
    max_edges: int,
    include_labels: bool,
    space: Space = SPACE_PROJECTION,
    bbox: tuple[float, float, float, float] | None = None,
    color_property: str | None = None,
    filters: GeoWindowFilters | None = None,
) -> tuple[_BinaryBody, dict[str, str], int] | None:
    artifact = get_network_graph_binary_window_artifact_metadata(
        projection,
        exclusion=projection_artifact_exclusion(session, projection=projection),
        max_nodes=max_nodes,
        max_edges=max_edges,
        include_labels=include_labels,
        space=space,
        bbox=bbox,
        color_property=color_property,
        filters=filters,
    )
    # Metadata is only a pointer. A deleted/expired blob is a cache miss and
    # must take the durable worker path; returning None here would let the
    # caller fall through to an inline rebuild.
    if _artifact_body_if_present(artifact, tenant_id=projection.tenant_id) is not None:
        return None
    # A small projection packs the miss inside this request instead (see
    # ``_binary_window_artifact_for_read``): no request row, no worker, no 202.
    if _window_miss_builds_inline(project.id, projection):
        return None
    # A viewport miss is also a background build. Persist the exact shape even
    # when the projection itself is already running; a generic projection run
    # does not know which viewport, filters, or colour property was requested.
    artifact_request = enqueue_network_graph_artifact_request(
        session,
        project=project,
        projection=projection,
        variant="window",
        include_labels=include_labels,
        color_property=color_property,
        space=space,
        max_nodes=max_nodes,
        max_edges=max_edges,
        bbox=bbox,
        filters=filters,
        output_unregistered=True,
    )
    graph_projection = _network_projection_meta(
        session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        projection=projection,
        status=projection_status,
        current_signature=current_signature,
        can_recompute="ontology.data.write" in caller_capabilities,
    )
    graph_projection["artifact_request"] = artifact_request_metadata(artifact_request)
    return _binary_preparing_response(
        {
            # Same recognized message as the projection 202s: the frontend
            # polls on this exact string and treated the old window-specific
            # wording as a hard error.
            "message": _PROJECTION_PREPARING_MESSAGE,
            "graph_projection": graph_projection,
        },
    )


def _binary_cached_response_if_current(
    session,
    *,
    project: Project,
    include_labels: bool,
    if_none_match: str | None,
    color_property: str | None = None,
) -> tuple[_BinaryBody, dict[str, str], int] | None:
    if not if_none_match:
        return None
    projection = load_network_graph_projection(
        session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    if projection is None or projection.layout_algorithm != NETWORK_GRAPH_LAYOUT_ALGORITHM:
        return None
    artifact = get_network_graph_binary_artifact_metadata(
        projection,
        exclusion=projection_artifact_exclusion(session, projection=projection),
        include_labels=include_labels,
        color_property=color_property,
    )
    if (
        artifact is None
        or _artifact_body_if_present(artifact, tenant_id=project.tenant_id) is None
        or not _etag_matches(if_none_match, str(artifact["sha256"]))
    ):
        return None
    active_revision_id = active_entity_graph_revision_id(session, project_id=project.id)
    active_revision_token = str(active_revision_id) if active_revision_id is not None else None
    if (projection.metadata_json or {}).get(
        "active_entity_graph_revision_id"
    ) != active_revision_token:
        return None
    return _binary_response_payload(b"", artifact, projection, if_none_match, None)


def _current_binary_artifact_from_cache(
    session,
    *,
    projection,
    include_labels: bool,
    color_property: str | None = None,
):
    # A current metadata row plus a live blob is already a complete artifact.
    # This helper is deliberately cache-only. Builders run in a worker; their
    # cache-hit contract returns ``get()`` bytes, which duplicates a
    # million-node object in API memory before the response can start.
    cached = get_network_graph_binary_artifact_metadata(
        projection,
        exclusion=projection_artifact_exclusion(session, projection=projection),
        include_labels=include_labels,
        color_property=color_property,
    )
    cached_body = _artifact_body_if_present(cached, tenant_id=projection.tenant_id)
    if cached_body is not None:
        return cached_body, cached, projection
    raise RuntimeError(
        "network graph binary cache miss escaped the worker queue; refusing to build in HTTP"
    )


def _binary_window_artifact_for_read(
    session,
    *,
    projection,
    max_nodes: int,
    max_edges: int,
    include_labels: bool,
    space: Space = SPACE_PROJECTION,
    bbox: tuple[float, float, float, float] | None = None,
    color_property: str | None = None,
    filters: GeoWindowFilters | None = None,
):
    if inline_binary_work_fits(projection):
        # Cache hit or the inline build ``_window_miss_builds_inline`` admitted;
        # ``ensure_`` serves the first from memory or storage and packs the second.
        data, artifact = ensure_network_graph_binary_window_artifact(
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
        return data, artifact, projection
    cached = get_network_graph_binary_window_artifact_metadata(
        projection,
        exclusion=projection_artifact_exclusion(session, projection=projection),
        max_nodes=max_nodes,
        max_edges=max_edges,
        include_labels=include_labels,
        space=space,
        bbox=bbox,
        color_property=color_property,
        filters=filters,
    )
    cached_body = _artifact_body_if_present(cached, tenant_id=projection.tenant_id)
    if cached_body is not None:
        return cached_body, cached, projection
    raise RuntimeError(
        "network graph binary window cache miss escaped the worker queue; refusing to build in HTTP"
    )


def _binary_response_payload(
    payload: bytes | StoredArtifactBody,
    artifact: dict,
    projection,
    if_none_match: str | None,
    accept_encoding: str | None,
    *,
    extra_headers: dict[str, str] | None = None,
) -> tuple[_BinaryBody, dict[str, str], int]:
    sha256 = str(artifact["sha256"])
    projection_id = artifact.get("projection_id")
    if projection_id is None:
        projection_id = str(projection.id)
    headers = {
        "Cache-Control": "private, no-cache",
        "ETag": f'"{sha256}"',
        "X-Lodge-Network-Graph-Format": NETWORK_GRAPH_BINARY_FORMAT,
        "X-Lodge-Network-Graph-Sha256": sha256,
        "X-Lodge-Network-Graph-Projection": str(projection_id),
        "X-Lodge-Network-Graph-Nodes": str(artifact.get("node_count", "")),
        "X-Lodge-Network-Graph-Edges": str(artifact.get("edge_count", "")),
        "X-Lodge-Network-Graph-Bytes": str(artifact.get("byte_size", "")),
    }
    if extra_headers:
        headers.update(extra_headers)
    if _etag_matches(if_none_match, sha256):
        return b"", headers, status.HTTP_304_NOT_MODIFIED
    if isinstance(payload, StoredArtifactBody):
        # Cached artifacts are sent as-is. Recompressing a multi-gigabyte
        # object for every viewer spends bounded but unnecessary CPU and
        # creates a second streaming lifecycle; the object store already
        # provides backpressured delivery and this length is exact.
        headers["Content-Length"] = str(payload.size)
        return payload, headers, status.HTTP_200_OK
    if (
        (artifact.get("render_mode") != "id_map" or artifact.get("include_labels") is True)
        and (payload.size if isinstance(payload, StoredArtifactBody) else len(payload)) >= 8_000_000
        and _accepts_gzip(accept_encoding)
    ):
        headers["Content-Encoding"] = "gzip"
        headers["Vary"] = "Accept-Encoding"
        return gzip.compress(payload, compresslevel=1), headers, status.HTTP_200_OK
    return payload, headers, status.HTTP_200_OK


def _stale_binary_headers(
    *,
    projection_status: str,
    current_signature: str | None,
    execution,
) -> dict[str, str]:
    if projection_status == "fresh":
        return {}
    headers = {
        "X-Lodge-Network-Graph-Projection-Status": projection_status,
        "X-Lodge-Network-Graph-Pending": "1",
    }
    if current_signature:
        headers["X-Lodge-Network-Graph-Current-Signature"] = current_signature
    if execution is not None:
        headers["X-Lodge-Network-Graph-Execution-Status"] = str(execution.status)
    return headers


def _binary_preparing_response(content: dict) -> tuple[bytes, dict[str, str], int]:
    return (
        json.dumps(content, separators=(",", ":")).encode("utf-8"),
        {
            "Cache-Control": "private, no-store",
            "X-Lodge-Network-Graph-Pending": "1",
        },
        status.HTTP_202_ACCEPTED,
    )


def _accepts_gzip(accept_encoding: str | None) -> bool:
    return any(
        token.strip().split(";", 1)[0].lower() == "gzip"
        for token in (accept_encoding or "").split(",")
    )


def _etag_matches(if_none_match: str | None, sha256: str) -> bool:
    if not if_none_match:
        return False
    return any(token.strip().strip('"') == sha256 for token in if_none_match.split(","))
