"""Worker asset that packs one exact graph artifact request."""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import Any, Literal, cast

from sqlmodel import col, select

from backend.core.middleware.tenant_context import tenant_scope
from backend.core.network.projections.binary import (
    ensure_network_graph_binary_artifact,
    ensure_network_graph_binary_ids_artifact,
    ensure_network_graph_binary_overview_artifact,
    ensure_network_graph_binary_window_artifact,
)
from backend.core.network.projections.binary.build_control import (
    BinaryArtifactCancelled,
    BinaryBuildControl,
    binary_build_control,
)
from backend.core.network.projections.binary.builders_aux_streaming import (
    build_network_graph_binary_overview_artifact_stream,
)
from backend.core.network.projections.binary.builders_full_streaming import (
    build_network_graph_binary_artifact_stream,
)
from backend.core.network.projections.binary.public_transform import (
    PublicBinaryTransformCancelled,
)
from backend.core.network.projections.binary.public_transform_queries import (
    refuse_foreign_projection,
)
from backend.core.network.projections.binary.request_access import request_exclusion
from backend.core.network.projections.binary.requests import (
    NETWORK_GRAPH_ARTIFACT_ASSET_KEY,
    NETWORK_GRAPH_ARTIFACT_PARTITION_SPEC,
    _stored_output_is_current,
    request_filters,
)
from backend.core.network.projections.gated_counts import project_has_record_access
from backend.models.assets.embed_tokens import AssetEmbedToken
from backend.models.publishing import PublishedDataset
from backend.models.workspaces.network_graph_artifact_requests import (
    NetworkGraphArtifactRequest,
    NetworkGraphArtifactRequestStatus,
)
from backend.models.workspaces.network_graph_projections import NetworkGraphProjection
from backend.modules.asset_graph.artifacts.public_binary import build_public_graph_artifact
from backend.modules.asset_graph.artifacts.public_binary_codec import PublicNodeCodec
from backend.modules.asset_graph.artifacts.public_graph_counts import public_graph_counts
from backend.modules.asset_graph.artifacts.public_source_storage import StreamBackedStorage
from backend.modules.asset_graph.assets.network_artifact_monitor import (
    ArtifactMonitor as _ArtifactMonitor,
)
from backend.modules.asset_graph.core.registry import asset
from backend.modules.asset_graph.runtime.deadline import (
    GraphExecutionDeadline,
    graph_execution_scope,
)
from backend.modules.asset_graph.runtime.runner import RunContext
from backend.modules.object_storage.factory import get_object_storage

logger = logging.getLogger(__name__)


def _build_public_artifact(
    session,
    request: NetworkGraphArtifactRequest,
    projection: NetworkGraphProjection,
    monitor: _ArtifactMonitor,
) -> dict[str, Any]:
    token = session.get(AssetEmbedToken, request.token_id)
    if token is None or token.tenant_id != projection.tenant_id:
        raise ValueError("public graph artifact token is invalid")
    publication = session.get(PublishedDataset, token.asset_id)
    payload = publication.payload if publication is not None else None
    if (
        token.asset_kind != "published_dataset"
        or token.content_mode != "interactive_network"
        or publication is None
        or publication.tenant_id != projection.tenant_id
        or not isinstance(payload, dict)
        or payload.get("source_kind") != "entities"
        or publication.source_type != "network"
        or publication.source_id is None
        or publication.project_id != projection.project_id
    ):
        raise ValueError("public graph artifact publication binding is invalid")
    # A projection holding another project's nodes is refused with its own reason
    # before the project-wide probe, which would also refuse it.
    refuse_foreign_projection(session, projection.id)
    if project_has_record_access(session, projection.project_id):
        # The public artifact is keyed on graph topology and shared by every
        # visitor of the token, so it cannot follow a record or an embed
        # restriction on the graph. The API refuses to serve it for such a
        # project too.
        raise ValueError("public graph artifacts are unavailable for a project with restrictions")
    counts = public_graph_counts(session, projection)
    streamed = (
        build_network_graph_binary_overview_artifact_stream(
            session,
            projection=projection,
            progress_callback=monitor.progress,
        )
        if request.variant == "overview"
        else build_network_graph_binary_artifact_stream(
            session,
            projection=projection,
            progress_callback=monitor.progress,
        )
    )
    try:
        with streamed.open() as source_stream:
            source_storage = StreamBackedStorage(get_object_storage(), source_stream)
            result = build_public_graph_artifact(
                storage=cast(Any, source_storage),
                source_key="public-source-stream",
                session=session,
                projection=projection,
                token=token,
                codec=PublicNodeCodec(token),
                mode=cast(Literal["overview", "full"], request.variant),
                counts=counts,
                progress_callback=monitor.progress,
                cancel_check=monitor.cancel_requested_fresh,
                expected_source_size=int(streamed.artifact["byte_size"]),
                expected_source_sha256=str(streamed.artifact["sha256"]),
            )
    finally:
        streamed.cleanup()
    return {
        "blob_key": result.blob_key,
        "sha256": result.sha256,
        "byte_size": result.size,
        "node_count": result.node_count,
        "edge_count": result.edge_count,
        "published_new": result.published_new,
    }


def _terminal_request(
    request_id: uuid.UUID,
    *,
    status: str,
    artifact: dict[str, Any] | None = None,
    error: str | None = None,
) -> dict[str, Any]:
    """Choose one terminal state under a fresh row lock.

    The build transaction is committed or rolled back before this function is
    called. Keeping lifecycle transition in a short independent transaction
    prevents partial projection metadata from being committed by an exception
    handler and makes a cancel request racing the final write deterministic.
    """

    import backend.workers.runtime as runtime

    with runtime.get_session() as session:
        request = session.execute(
            select(NetworkGraphArtifactRequest)
            .where(col(NetworkGraphArtifactRequest.id) == request_id)
            .with_for_update()
        ).scalar_one_or_none()
        if request is None:
            raise ValueError("network graph artifact request disappeared")
        if status == NetworkGraphArtifactRequestStatus.SUCCEEDED and (
            request.status
            in {
                NetworkGraphArtifactRequestStatus.QUEUED,
                NetworkGraphArtifactRequestStatus.RUNNING,
            }
            and request.cancel_requested_at is not None
        ):
            status = NetworkGraphArtifactRequestStatus.CANCELLED
        request.status = status
        request.stage = (
            "complete" if status == NetworkGraphArtifactRequestStatus.SUCCEEDED else status
        )
        request.finished_at = datetime.now(timezone.utc)
        request.heartbeat_at = request.finished_at
        if status == NetworkGraphArtifactRequestStatus.CANCELLED:
            request.cancelled_at = request.finished_at
            request.blob_key = None
            request.sha256 = None
            request.byte_size = None
            request.node_count = None
            request.edge_count = None
        if error is not None:
            request.last_error = error
        if artifact is not None and status == NetworkGraphArtifactRequestStatus.SUCCEEDED:
            request.blob_key = artifact.get("blob_key")
            request.sha256 = artifact.get("sha256")
            request.byte_size = artifact.get("byte_size")
            request.node_count = artifact.get("node_count")
            request.edge_count = artifact.get("edge_count")
            request.rows_processed = int(artifact.get("node_count") or 0)
            request.rows_total = request.rows_processed
        session.add(request)
        session.commit()
        return {"request_id": str(request.id), "status": request.status}


def _remove_new_public_artifact(
    artifact: dict[str, Any] | None,
    *,
    tenant_id: uuid.UUID,
) -> None:
    """Remove a public object published before a worker transaction failed."""

    if not artifact or not artifact.get("published_new"):
        return
    blob_key = artifact.get("blob_key")
    if not isinstance(blob_key, str):
        return
    with tenant_scope(tenant_id):
        get_object_storage().delete(blob_key)


def _request(context: RunContext) -> NetworkGraphArtifactRequest:
    if not context.partition_key:
        raise ValueError("network graph artifact requires a request partition")
    try:
        request_id = uuid.UUID(context.partition_key)
    except ValueError as exc:
        raise ValueError("network graph artifact request partition is not a UUID") from exc
    request = context.session.get(NetworkGraphArtifactRequest, request_id)
    if request is None:
        raise ValueError(f"network graph artifact request {request_id} not found")
    return request


@asset(
    key=NETWORK_GRAPH_ARTIFACT_ASSET_KEY,
    description="Builds one persisted packed graph artifact requested by a graph reader.",
    group="network",
    partitions=NETWORK_GRAPH_ARTIFACT_PARTITION_SPEC,
)
def materialize_network_graph_binary_artifact(*, context: RunContext) -> dict[str, Any]:
    request = _request(context)
    session = context.session
    if request.cancel_requested_at is not None:
        session.rollback()
        return _terminal_request(
            request.id,
            status=NetworkGraphArtifactRequestStatus.CANCELLED,
        )
    projection = session.get(NetworkGraphProjection, request.projection_id)
    if (
        projection is None
        or projection.project_id != request.project_id
        or projection.tenant_id != request.tenant_id
    ):
        raise ValueError("network graph artifact projection binding is invalid")
    if projection.tenant_id is None:
        raise ValueError("network graph artifact projection has no tenant")
    from backend.core.network.projections.binary.property_revision import artifact_request_signature

    if (
        artifact_request_signature(projection, request.color_property, request_filters(request))
        != request.projection_signature
    ):
        raise ValueError("network graph artifact request targets an obsolete projection")
    request.status = NetworkGraphArtifactRequestStatus.RUNNING
    request.stage = "packing"
    request.started_at = datetime.now(timezone.utc)
    request.heartbeat_at = request.started_at
    session.add(request)
    session.flush()
    # Release the initial row update before progress/cancel sessions begin to
    # inspect it. The artifact metadata write remains in the worker session;
    # only lifecycle state is independently durable while packing runs.
    session.commit()
    monitor = _ArtifactMonitor(request.id)
    deadline = context.deadline or GraphExecutionDeadline.from_now()
    artifact: dict[str, Any] | None = None
    try:
        exclusion = (
            None
            if request.variant == "analysis"
            else request_exclusion(session, request, projection)
        )
        with graph_execution_scope(session, deadline, monitor):
            with binary_build_control(
                BinaryBuildControl(
                    progress=monitor.progress,
                    cancel=monitor.cancel_requested,
                    cancel_fresh=monitor.cancel_requested_fresh,
                )
            ):
                with tenant_scope(projection.tenant_id):
                    if request.variant == "analysis":
                        from backend.core.network.projections.viewer_worker import (
                            build_viewer_analysis,
                        )

                        artifact = build_viewer_analysis(
                            session, request, projection, monitor, deadline
                        )
                    elif request.request_kind == "public":
                        artifact = _build_public_artifact(session, request, projection, monitor)
                    elif request.variant == "full":
                        _, artifact = ensure_network_graph_binary_artifact(
                            session,
                            projection=projection,
                            exclusion=exclusion,
                            include_labels=request.include_labels,
                            color_property=request.color_property,
                            return_data=False,
                            progress_callback=monitor.progress,
                        )
                    elif request.variant == "overview":
                        _, artifact = ensure_network_graph_binary_overview_artifact(
                            session,
                            projection=projection,
                            exclusion=exclusion,
                            return_data=False,
                            progress_callback=monitor.progress,
                        )
                    elif request.variant == "ids":
                        _, artifact = ensure_network_graph_binary_ids_artifact(
                            session,
                            projection=projection,
                            exclusion=exclusion,
                            return_data=False,
                            progress_callback=monitor.progress,
                        )
                    else:
                        bbox = tuple(request.bbox_json) if request.bbox_json else None
                        _, artifact = ensure_network_graph_binary_window_artifact(
                            session,
                            projection=projection,
                            exclusion=exclusion,
                            max_nodes=request.max_nodes or 1,
                            max_edges=request.max_edges or 1,
                            include_labels=request.include_labels,
                            space=cast(Literal["projection", "lnglat"], request.space),
                            bbox=cast(tuple[float, float, float, float] | None, bbox),
                            color_property=request.color_property,
                            filters=request_filters(request),
                        )
                    request.blob_key = artifact.get("blob_key")
                    request.sha256 = artifact.get("sha256")
                    request.byte_size = artifact.get("byte_size")
                    request.node_count = artifact.get("node_count")
                    request.edge_count = artifact.get("edge_count")
                    if request.variant != "analysis" and not _stored_output_is_current(request):
                        raise RuntimeError(
                            "network graph artifact output failed storage verification"
                        )
        # Lock the request immediately before publication. A cancellation
        # that wins this lock is rolled back (including any newly uploaded
        # blob); a build that wins marks the request succeeded in the same
        # transaction as its projection metadata.
        with graph_execution_scope(session, deadline, monitor):
            request = session.execute(
                select(NetworkGraphArtifactRequest)
                .where(col(NetworkGraphArtifactRequest.id) == request.id)
                .with_for_update()
                .execution_options(populate_existing=True)
            ).scalar_one()
            if request.cancel_requested_at is not None:
                raise BinaryArtifactCancelled("network graph artifact packing cancelled")
            filters = request_filters(request)
            if request.color_property is not None or (filters and filters.prop):
                session.refresh(projection, with_for_update={"read": True})
            if (
                artifact_request_signature(projection, request.color_property, filters)
                != request.projection_signature
            ):
                raise ValueError(
                    "network graph artifact request targets an obsolete property revision"
                )
            request.status = NetworkGraphArtifactRequestStatus.SUCCEEDED
            request.stage = "complete"
            request.finished_at = datetime.now(timezone.utc)
            request.heartbeat_at = request.finished_at
            request.blob_key = artifact.get("blob_key")
            request.sha256 = artifact.get("sha256")
            request.byte_size = artifact.get("byte_size")
            request.node_count = artifact.get("node_count")
            request.edge_count = artifact.get("edge_count")
            request.rows_processed = int(artifact.get("node_count") or 0)
            request.rows_total = request.rows_processed
            session.add(request)
            session.commit()
    except (BinaryArtifactCancelled, PublicBinaryTransformCancelled):
        session.rollback()
        _remove_new_public_artifact(artifact, tenant_id=cast(uuid.UUID, projection.tenant_id))
        return _terminal_request(
            request.id,
            status=NetworkGraphArtifactRequestStatus.CANCELLED,
        )
    except Exception as exc:
        logger.exception("network graph artifact request %s failed", request.id)
        session.rollback()
        _remove_new_public_artifact(artifact, tenant_id=cast(uuid.UUID, projection.tenant_id))
        _terminal_request(
            request.id,
            status=NetworkGraphArtifactRequestStatus.FAILED,
            error=f"{type(exc).__name__}: artifact build failed",
        )
        raise
    return _terminal_request(
        request.id,
        status=NetworkGraphArtifactRequestStatus.SUCCEEDED,
        artifact=artifact,
    )


def register_network_graph_binary_artifact_asset() -> None:
    asset(
        key=NETWORK_GRAPH_ARTIFACT_ASSET_KEY,
        description="Builds one persisted packed graph artifact requested by a graph reader.",
        group="network",
        partitions=NETWORK_GRAPH_ARTIFACT_PARTITION_SPEC,
    )(materialize_network_graph_binary_artifact)
