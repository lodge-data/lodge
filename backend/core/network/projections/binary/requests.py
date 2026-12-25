"""Durable queue for graph artifact shapes requested outside projection prewarm."""

from __future__ import annotations

import hashlib
import json
import math
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, cast

from sqlalchemy import or_
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlmodel import Session, col, select

from backend.core.network.projections.binary.property_revision import artifact_request_signature
from backend.core.network.projections.binary.request_access import request_access_spec
from backend.core.network.projections.binary.window_filters import GeoWindowFilters
from backend.core.network.projections.windows.space import SPACE_LNGLAT, SPACE_PROJECTION
from backend.core.ontology.branch_scope import current_project_branch_id, exact_branch_scope_clause
from backend.models.projects.projects import Project
from backend.models.workspaces.network_graph_artifact_requests import (
    NetworkGraphArtifactRequest,
    NetworkGraphArtifactRequestStatus,
)
from backend.models.workspaces.network_graph_projections import NetworkGraphProjection
from backend.modules.asset_graph.core.dynamic_partitions import (
    DynamicPartitionsSpec,
    add_partition_key,
    remove_partition_key,
)
from backend.modules.asset_graph.dispatch.single import enqueue_asset_execution
from backend.modules.object_storage.factory import get_object_storage

NETWORK_GRAPH_ARTIFACT_ASSET_KEY = "network_graph_binary_artifact"
NETWORK_GRAPH_ARTIFACT_PARTITION_SPEC = DynamicPartitionsSpec(
    name="network_graph_artifact_requests"
)
_SUCCEEDED_REBUILD_AFTER = timedelta(seconds=15)
_TERMINAL_REQUEST_STATUSES = frozenset(
    {
        NetworkGraphArtifactRequestStatus.SUCCEEDED,
        NetworkGraphArtifactRequestStatus.FAILED,
        NetworkGraphArtifactRequestStatus.CANCELLED,
    }
)


def _stored_output_is_current(request: NetworkGraphArtifactRequest) -> bool:
    """Validate the durable output pointer before reusing a terminal row."""

    if request.variant == "analysis":
        return request.status == NetworkGraphArtifactRequestStatus.SUCCEEDED
    key = request.blob_key
    digest = request.sha256
    size = request.byte_size
    if (
        not isinstance(key, str)
        or not isinstance(digest, str)
        or len(digest) != 64
        or any(character not in "0123456789abcdef" for character in digest.lower())
        or not isinstance(size, int)
        or size < 0
        or (not key.startswith("public-graph/") and digest[:16] not in key.rsplit("/", 1)[-1])
    ):
        return False
    storage = get_object_storage()
    try:
        # ``byte_size`` is logical plaintext size. ``stored_size`` is
        # deliberately physical bytes and differs for encrypted backends, so
        # content-addressed identity plus a live object is the reusable cache
        # contract; delivery verifies the logical byte count after decrypting.
        return storage.exists(key)
    except Exception:  # noqa: BLE001 - a storage outage is a cache miss
        return False


def _finished_before(request: NetworkGraphArtifactRequest, age: timedelta) -> bool:
    finished = request.finished_at
    if finished is None:
        return True
    if finished.tzinfo is None:
        finished = finished.replace(tzinfo=timezone.utc)
    return finished <= datetime.now(timezone.utc) - age


def _canonical_request(
    *,
    variant: str,
    request_kind: str,
    token_id: uuid.UUID | None,
    include_labels: bool,
    color_property: str | None,
    space: str,
    max_nodes: int | None,
    max_edges: int | None,
    bbox: tuple[float, float, float, float] | None,
    filters: GeoWindowFilters | None,
) -> dict[str, Any]:
    if request_kind not in {"internal", "public"}:
        raise ValueError("artifact request kind is invalid")
    if request_kind == "public" and token_id is None:
        raise ValueError("public artifact request requires an embed token")
    if variant not in {"full", "overview", "ids", "window", "analysis"}:
        raise ValueError("artifact variant is invalid")
    if request_kind == "public" and variant not in {"full", "overview"}:
        raise ValueError("public artifacts only support full or overview mode")
    if color_property is not None:
        if len(color_property) > 256 or any(ord(c) < 32 for c in color_property):
            raise ValueError("color_property is invalid")
        color_property = color_property.strip()
        if not color_property:
            raise ValueError("color_property must not be empty")
    if space not in {SPACE_PROJECTION, SPACE_LNGLAT}:
        raise ValueError("artifact space is invalid")
    # These shapes have no meaningful values for the other dimensions. Fold
    # their defaults into one canonical identity so repeated browser polls
    # cannot create separate queue rows for equivalent artifacts.
    if variant in {"full", "overview", "ids", "analysis"}:
        if space != SPACE_PROJECTION or bbox is not None or filters:
            raise ValueError("relational artifacts only support the projection space")
        if max_nodes is not None or max_edges is not None:
            raise ValueError("relational artifacts do not accept window limits")
    if variant in {"overview", "ids", "analysis"}:
        include_labels = False
        color_property = None
    if variant == "window":
        if max_nodes is None or not 1 <= max_nodes <= 100_000:
            raise ValueError("window max_nodes must be between 1 and 100000")
        if max_edges is None or not 1 <= max_edges <= 200_000:
            raise ValueError("window max_edges must be between 1 and 200000")
    if bbox is not None:
        if len(bbox) != 4 or not all(math.isfinite(value) for value in bbox):
            raise ValueError("artifact bbox must contain four finite values")
    filter_json = {
        "entity_types": list(filters.entity_types) if filters else [],
        "relationship_types": list(filters.relationship_types) if filters else [],
        "prop": list(filters.prop) if filters else [],
        "center_entity_ids": list(filters.center_entity_ids) if filters else [],
        "hops": filters.hops if filters else 1,
    }
    return {
        "variant": variant,
        "request_kind": request_kind,
        "token_id": str(token_id) if token_id is not None else None,
        "include_labels": bool(include_labels),
        "color_property": color_property,
        "space": space,
        "max_nodes": max_nodes,
        "max_edges": max_edges,
        "bbox": list(bbox) if bbox is not None else None,
        "filters": filter_json,
    }


def enqueue_network_graph_artifact_request(
    session: Session,
    *,
    project: Project,
    projection: NetworkGraphProjection,
    variant: str,
    request_kind: str = "internal",
    token_id: uuid.UUID | None = None,
    include_labels: bool,
    color_property: str | None,
    space: str,
    max_nodes: int | None,
    max_edges: int | None,
    bbox: tuple[float, float, float, float] | None,
    filters: GeoWindowFilters | None,
    project_branch_id: uuid.UUID | None = None,
    retry_terminal: bool = False,
    output_unregistered: bool = False,
    analysis_operation: str = "aggregate",
) -> NetworkGraphArtifactRequest:
    """Queue (or join) the worker build of one artifact shape.

    ``output_unregistered`` is for callers that just looked this shape up in
    the projection's artifact metadata and missed. A succeeded row cannot be
    what serves them: a geo placement refresh on another view's read, the
    metadata entry cap, or a materialization can each retire the registered
    artifact without changing the graph signature this row is keyed on, and
    the row then reported success forever while a map view polled "being
    prepared". Such a row is rebuilt, but not within
    ``_SUCCEEDED_REBUILD_AFTER`` of its last build: a fresh output that still
    misses would miss again, and polling must not turn that into a loop.
    """
    spec = _canonical_request(
        variant=variant,
        request_kind=request_kind,
        token_id=token_id,
        include_labels=include_labels,
        color_property=color_property,
        space=space,
        max_nodes=max_nodes,
        max_edges=max_edges,
        bbox=bbox,
        filters=filters,
    )
    if variant == "analysis":
        from backend.core.network.projections.viewer_analysis_authority import analysis_identity

        spec["filters"]["_analysis_identity"] = analysis_identity(
            session, projection, operation=analysis_operation
        )
    else:
        spec["filters"].update(request_access_spec(session, projection))
    signature = artifact_request_signature(projection, spec["color_property"], filters)
    request_key = json.dumps(spec, sort_keys=True, separators=(",", ":"))
    dedupe_key = hashlib.sha256(
        f"{project.id}:{projection.id}:{signature}:{request_key}".encode()
    ).hexdigest()
    branch_id = project_branch_id if project_branch_id is not None else current_project_branch_id()
    scope_key = str(branch_id) if branch_id is not None else "__default__"
    values = {
        "tenant_id": project.tenant_id,
        "project_branch_id": branch_id,
        "project_id": project.id,
        "projection_id": projection.id,
        "projection_signature": signature,
        "dedupe_key": dedupe_key,
        "scope_key": scope_key,
        "request_kind": spec["request_kind"],
        "token_id": token_id,
        "variant": spec["variant"],
        "include_labels": spec["include_labels"],
        "color_property": spec["color_property"],
        "space": spec["space"],
        "max_nodes": spec["max_nodes"],
        "max_edges": spec["max_edges"],
        "bbox_json": spec["bbox"],
        "filters_json": spec["filters"],
    }
    # The request is a work queue. A select-then-insert pair admits duplicate
    # rows under concurrent cache misses; the unique key must arbitrate the
    # race in PostgreSQL, and only the winner registers/enqueues work.
    inserted_id = session.execute(
        pg_insert(NetworkGraphArtifactRequest)
        .values(id=uuid.uuid4(), **values)
        .on_conflict_do_nothing(index_elements=["dedupe_key", "scope_key"])
        .returning(cast(Any, NetworkGraphArtifactRequest.id))
    ).scalar_one_or_none()
    created = inserted_id is not None
    request = (
        session.get(NetworkGraphArtifactRequest, inserted_id)
        if created
        else session.exec(
            select(NetworkGraphArtifactRequest).where(
                col(NetworkGraphArtifactRequest.dedupe_key) == dedupe_key,
                col(NetworkGraphArtifactRequest.scope_key) == scope_key,
            )
        ).one_or_none()
    )
    if request is None:
        # Under READ COMMITTED this should only be possible if the winner was
        # deleted between the insert conflict and lookup; retrying the same
        # atomic insert gives the caller a deterministic result.
        raise RuntimeError("artifact request disappeared during deduplication")
    if created:
        add_partition_key(session, NETWORK_GRAPH_ARTIFACT_PARTITION_SPEC, str(request.id))
    requeue = False
    if request.status == NetworkGraphArtifactRequestStatus.SUCCEEDED and (
        not _stored_output_is_current(request)
        or (output_unregistered and _finished_before(request, _SUCCEEDED_REBUILD_AFTER))
    ):
        request.mark_queued()
        requeue = True
    elif retry_terminal and request.status in {
        NetworkGraphArtifactRequestStatus.FAILED,
        NetworkGraphArtifactRequestStatus.CANCELLED,
    }:
        request.mark_queued()
        requeue = True
    if variant == "analysis" and request.status in {
        NetworkGraphArtifactRequestStatus.QUEUED,
        NetworkGraphArtifactRequestStatus.RUNNING,
    }:
        from backend.core.network.projections.viewer_analysis_authority import authorize_analysis

        session.flush()
        authorize_analysis(session, request, projection, operation=analysis_operation)
    if created or requeue:
        enqueue_asset_execution(
            session,
            NETWORK_GRAPH_ARTIFACT_ASSET_KEY,
            partition_key=str(request.id),
            source="network_binary_artifact_request",
            tenant_id=project.tenant_id,
        )
    return request


def request_filters(request: NetworkGraphArtifactRequest) -> GeoWindowFilters | None:
    values = request.filters_json
    filters = GeoWindowFilters(
        entity_types=tuple(values.get("entity_types") or ()),
        relationship_types=tuple(values.get("relationship_types") or ()),
        prop=tuple(values.get("prop") or ()),
        center_entity_ids=tuple(values.get("center_entity_ids") or ()),
        hops=int(values.get("hops") or 1),
    )
    return filters if filters else None


def artifact_request_metadata(request: NetworkGraphArtifactRequest) -> dict[str, Any]:
    return {
        "id": str(request.id),
        "kind": request.request_kind,
        "status": request.status,
        "stage": request.stage,
        "rows_processed": request.rows_processed,
        "rows_total": request.rows_total,
        "heartbeat_at": request.heartbeat_at.isoformat() if request.heartbeat_at else None,
        "last_error": request.last_error,
        "cancel_requested_at": (
            request.cancel_requested_at.isoformat() if request.cancel_requested_at else None
        ),
        "sha256": request.sha256,
        "byte_size": request.byte_size,
        "node_count": request.node_count,
        "edge_count": request.edge_count,
    }


def prune_network_graph_artifact_requests(
    session: Session,
    *,
    projection_id: uuid.UUID,
    current_signature: str,
    terminal_before: datetime | None = None,
    keep_terminal: int = 32,
    batch_size: int = 256,
) -> int:
    """Remove an explicitly bounded batch of obsolete terminal requests.

    This is a maintenance operation, not part of enqueue or status reads. It
    keeps every active request, packed requests for the current projection
    signature, and the newest ``keep_terminal`` terminal audit rows for older
    signatures. Callers own the transaction and must commit. Artifact blobs
    are intentionally not deleted here: projection metadata and its existing
    post-commit blob lifecycle are the source of truth, while
    ``_stored_output_is_current`` makes stale request pointers a cache miss.
    """

    if not current_signature:
        raise ValueError("current_signature must be non-empty")
    if not 0 <= keep_terminal <= 10_000:
        raise ValueError("keep_terminal must be between 0 and 10000")
    if not 1 <= batch_size <= 1_000:
        raise ValueError("batch_size must be between 1 and 1000")
    projection = session.get(NetworkGraphProjection, projection_id)
    current_signatures = [current_signature]
    if projection is not None:
        current_signatures.append(artifact_request_signature(projection, "color"))
    cutoff = terminal_before or (datetime.now(timezone.utc) - timedelta(days=7))
    rows = session.exec(
        select(NetworkGraphArtifactRequest)
        .where(
            col(NetworkGraphArtifactRequest.projection_id) == projection_id,
            or_(
                col(NetworkGraphArtifactRequest.projection_signature).not_in(current_signatures),
                col(NetworkGraphArtifactRequest.variant) == "analysis",
            ),
            col(NetworkGraphArtifactRequest.status).in_(_TERMINAL_REQUEST_STATUSES),
            col(NetworkGraphArtifactRequest.finished_at).is_not(None),
            col(NetworkGraphArtifactRequest.finished_at) < cutoff,
        )
        .order_by(
            col(NetworkGraphArtifactRequest.finished_at).desc(),
            col(NetworkGraphArtifactRequest.id).desc(),
        )
        .limit(keep_terminal + batch_size)
    ).all()
    stale = rows[keep_terminal:]
    for request in stale:
        remove_partition_key(
            session,
            NETWORK_GRAPH_ARTIFACT_PARTITION_SPEC,
            str(request.id),
        )
        session.delete(request)
    return len(stale)


def cancel_network_graph_artifact_request(
    session: Session,
    *,
    request_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
) -> NetworkGraphArtifactRequest | None:
    request = session.execute(
        select(NetworkGraphArtifactRequest)
        .where(
            col(NetworkGraphArtifactRequest.id) == request_id,
            exact_branch_scope_clause(NetworkGraphArtifactRequest),
        )
        .with_for_update()
    ).scalar_one_or_none()
    if request is None or request.tenant_id != tenant_id:
        return None
    if request.status in {
        NetworkGraphArtifactRequestStatus.QUEUED,
        NetworkGraphArtifactRequestStatus.RUNNING,
    }:
        request.cancel_requested_at = request.cancel_requested_at or datetime.now(timezone.utc)
        if request.status == NetworkGraphArtifactRequestStatus.QUEUED:
            request.status = NetworkGraphArtifactRequestStatus.CANCELLED
            request.stage = "cancelled"
            request.cancelled_at = request.cancel_requested_at
            request.finished_at = request.cancel_requested_at
        session.add(request)
    return request


def retry_network_graph_artifact_request(
    session: Session,
    *,
    request_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
) -> NetworkGraphArtifactRequest | None:
    """Explicitly retry one terminal request after project authorization."""

    request = session.exec(
        select(NetworkGraphArtifactRequest).where(
            col(NetworkGraphArtifactRequest.id) == request_id,
            exact_branch_scope_clause(NetworkGraphArtifactRequest),
        )
    ).one_or_none()
    if request is None or request.tenant_id != tenant_id:
        return None
    if request.status not in {
        NetworkGraphArtifactRequestStatus.FAILED,
        NetworkGraphArtifactRequestStatus.CANCELLED,
    }:
        return request
    project = session.get(Project, request.project_id)
    projection = session.get(NetworkGraphProjection, request.projection_id)
    if project is None or projection is None:
        return None
    bbox = cast(
        tuple[float, float, float, float] | None,
        tuple(request.bbox_json) if request.bbox_json else None,
    )
    return enqueue_network_graph_artifact_request(
        session,
        project=project,
        projection=projection,
        variant=request.variant,
        request_kind=request.request_kind,
        token_id=request.token_id,
        include_labels=request.include_labels,
        color_property=request.color_property,
        space=request.space,
        max_nodes=request.max_nodes,
        max_edges=request.max_edges,
        bbox=bbox,
        filters=request_filters(request),
        project_branch_id=request.project_branch_id,
        retry_terminal=True,
    )
