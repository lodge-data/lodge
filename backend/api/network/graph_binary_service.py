"""Worker-only cache selection for relational graph binaries."""

from __future__ import annotations

import uuid

from fastapi import HTTPException

from backend.api.deps import get_session
from backend.api.network.graph_binary_geo import _build_geo_binary_graph_response
from backend.api.network.graph_binary_helpers import (
    _PROJECTION_PREPARING_MESSAGE,
    _artifact_body_if_present,
    _binary_cached_response_if_current,
    _binary_preparing_response,
    _binary_response_payload,
    _binary_window_artifact_for_read,
    _binary_window_preparing_response_if_worker_active,
    _BinaryBody,
    _current_binary_artifact_from_cache,
    _etag_matches,
    _stale_binary_headers,
)
from backend.api.network.projection_state import (
    _enqueue_projection_recompute,
    _network_projection_meta,
    _projection_status,
)
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.network.projections.binary import (
    get_network_graph_binary_artifact_metadata,
    get_network_graph_binary_ids_artifact_metadata,
    get_network_graph_binary_overview_artifact_metadata,
    get_network_graph_binary_window_artifact_metadata,
)
from backend.core.network.projections.binary.color_property import resolve_color_property
from backend.core.network.projections.binary.exclusion import projection_artifact_exclusion
from backend.core.network.projections.binary.read_authority import binary_project_read_scope
from backend.core.network.projections.binary.requests import (
    artifact_request_metadata,
    enqueue_network_graph_artifact_request,
)
from backend.core.network.projections.binary.window_filters import GeoWindowFilters
from backend.core.network.projections.windows.space import SPACE_LNGLAT, SPACE_PROJECTION, Space
from backend.models.assets.graph_executions import AssetGraphExecution
from backend.models.projects.projects import Project


def _build_binary_graph_response(
    project_id: uuid.UUID,
    caller_capabilities: frozenset[str],
    include_labels: bool,
    overview: bool,
    ids_only: bool,
    max_nodes: int | None,
    max_edges: int | None,
    if_none_match: str | None,
    accept_encoding: str | None,
    space: Space = SPACE_PROJECTION,
    bbox: tuple[float, float, float, float] | None = None,
    color_property: str | None = None,
    filters: GeoWindowFilters | None = None,
) -> tuple[_BinaryBody, dict[str, str], int]:
    if space == SPACE_LNGLAT:
        return _build_geo_binary_graph_response(
            project_id,
            caller_capabilities=caller_capabilities,
            include_labels=include_labels,
            max_nodes=max_nodes,
            max_edges=max_edges,
            bbox=bbox,
            if_none_match=if_none_match,
            accept_encoding=accept_encoding,
            color_property=color_property,
            filters=filters,
        )
    with get_session() as session:
        execution: AssetGraphExecution | None = None
        project = session.get(Project, project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="Project not found")
        if max_nodes is None and not overview and not ids_only:
            cached_response = _binary_cached_response_if_current(
                session,
                project=project,
                include_labels=include_labels,
                if_none_match=if_none_match,
                color_property=color_property,
            )
            if cached_response is not None:
                return cached_response
        projection, projection_status, current_signature = _projection_status(
            session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            validate_freshness=max_nodes is None,
        )
        if color_property is not None and projection is not None:
            resolve_color_property(session, projection=projection, key=color_property)
        can_recompute = "ontology.data.write" in caller_capabilities
        if projection is None or projection_status != "fresh":
            # Recompute is cache maintenance, not a caller data write: ANY
            # authorized reader may queue it (enqueue coalesces onto an
            # existing execution, so this is idempotent). Gating it on write
            # capability left read-only viewers polling a stale artifact
            # nothing would ever refresh.
            execution = _enqueue_projection_recompute(
                session,
                project=project,
                source=f"network_binary_{projection_status}",
                reader_poll=True,
            )
            if projection is not None and (max_nodes is not None or max_edges is not None):
                window_nodes = min(
                    max_nodes if max_nodes is not None else projection.node_count,
                    projection.node_count,
                )
                window_edges = max_edges if max_edges is not None else window_nodes * 12
                artifact = get_network_graph_binary_window_artifact_metadata(
                    projection,
                    exclusion=projection_artifact_exclusion(session, projection=projection),
                    max_nodes=window_nodes,
                    max_edges=window_edges,
                    include_labels=include_labels,
                    color_property=color_property,
                )
                payload = _artifact_body_if_present(artifact, tenant_id=projection.tenant_id)
                if payload is not None and artifact is not None:
                    extra_headers = _stale_binary_headers(
                        projection_status=projection_status,
                        current_signature=current_signature,
                        execution=execution,
                    )
                    session.commit()
                    return _binary_response_payload(
                        payload,
                        artifact,
                        projection,
                        if_none_match,
                        accept_encoding,
                        extra_headers=extra_headers,
                    )
            # Full-artifact request against a stale-but-existing projection:
            # serve the artifact that matches the STALE projection row
            # instantly, with stale headers, and let the queued worker
            # recompute converge it. The projection is NEVER rebuilt inline
            # in a request — that path would block panes for a long time on
            # large projects. The read here is pure (metadata
            # match + blob get, no rebuild), so a race with an invalidation
            # degrades to the preparing response below, never to a build.
            if projection is not None:
                exclusion = projection_artifact_exclusion(session, projection=projection)
                if ids_only:
                    artifact_meta = get_network_graph_binary_ids_artifact_metadata(
                        projection, exclusion=exclusion
                    )
                elif overview:
                    artifact_meta = get_network_graph_binary_overview_artifact_metadata(
                        projection, exclusion=exclusion
                    )
                else:
                    artifact_meta = get_network_graph_binary_artifact_metadata(
                        projection,
                        exclusion=exclusion,
                        include_labels=include_labels,
                        color_property=color_property,
                    )
                if artifact_meta is not None:
                    payload = _artifact_body_if_present(
                        artifact_meta, tenant_id=projection.tenant_id
                    )
                    if payload is not None:
                        extra_headers = _stale_binary_headers(
                            projection_status=projection_status,
                            current_signature=current_signature,
                            execution=execution,
                        )
                        session.commit()
                        return _binary_response_payload(
                            payload,
                            artifact_meta,
                            projection,
                            if_none_match,
                            accept_encoding,
                            extra_headers=extra_headers,
                        )
            # No servable artifact for this shape (first-ever view, format
            # bump, or a colour variant that has never been packed): tell the
            # client to poll; the worker recompute is already queued.
            graph_projection = _network_projection_meta(
                session,
                project_id=project.id,
                tenant_id=project.tenant_id,
                projection=projection,
                status=projection_status,
                current_signature=current_signature,
                can_recompute=can_recompute,
                execution=execution,
            )
            session.commit()
            return _binary_preparing_response(
                {
                    "message": _PROJECTION_PREPARING_MESSAGE,
                    "graph_projection": graph_projection,
                },
            )
        if (overview or ids_only) and max_nodes is None:
            exclusion = projection_artifact_exclusion(session, projection=projection)
            cached_artifact = (
                get_network_graph_binary_ids_artifact_metadata(projection, exclusion=exclusion)
                if ids_only
                else get_network_graph_binary_overview_artifact_metadata(
                    projection, exclusion=exclusion
                )
            )
            if (
                cached_artifact is not None
                and _artifact_body_if_present(cached_artifact, tenant_id=projection.tenant_id)
                is not None
                and _etag_matches(
                    if_none_match,
                    str(cached_artifact["sha256"]),
                )
            ):
                return _binary_response_payload(
                    b"",
                    cached_artifact,
                    projection,
                    if_none_match,
                    accept_encoding,
                )
            cached_body = _artifact_body_if_present(cached_artifact, tenant_id=projection.tenant_id)
            if cached_body is not None and cached_artifact is not None:
                session.commit()
                return _binary_response_payload(
                    cached_body,
                    cached_artifact,
                    projection,
                    if_none_match,
                    accept_encoding,
                )
            # Artifact packing is worker work, including an overview/id-map
            # cache miss. Never turn a read request into a synchronous full
            # projection build or upload.
            artifact_request = enqueue_network_graph_artifact_request(
                session,
                project=project,
                projection=projection,
                variant="ids" if ids_only else "overview",
                include_labels=include_labels,
                color_property=None,
                space=SPACE_PROJECTION,
                max_nodes=None,
                max_edges=None,
                bbox=None,
                filters=None,
                output_unregistered=True,
            )
            graph_projection = _network_projection_meta(
                session,
                project_id=project.id,
                tenant_id=project.tenant_id,
                projection=projection,
                status=projection_status,
                current_signature=current_signature,
                can_recompute=can_recompute,
            )
            graph_projection["artifact_request"] = artifact_request_metadata(artifact_request)
            session.commit()
            return _binary_preparing_response(
                {
                    "message": _PROJECTION_PREPARING_MESSAGE,
                    "graph_projection": graph_projection,
                }
            )
        window_requested = (max_nodes is not None and max_nodes < projection.node_count) or (
            max_edges is not None and max_edges < projection.edge_count
        )
        if window_requested:
            window_nodes = min(
                max_nodes if max_nodes is not None else projection.node_count,
                projection.node_count,
            )
            window_edges = max_edges if max_edges is not None else window_nodes * 12
            preparing_response = _binary_window_preparing_response_if_worker_active(
                session,
                project=project,
                projection=projection,
                projection_status=projection_status,
                current_signature=current_signature,
                caller_capabilities=caller_capabilities,
                max_nodes=window_nodes,
                max_edges=window_edges,
                include_labels=include_labels,
                color_property=color_property,
            )
            if preparing_response is not None:
                # The queued request row is the answer; the session does not commit on exit.
                session.commit()
                return preparing_response
            payload, artifact, projection = _binary_window_artifact_for_read(
                session,
                projection=projection,
                max_nodes=window_nodes,
                max_edges=window_edges,
                include_labels=include_labels,
                color_property=color_property,
            )
            session.commit()
            return _binary_response_payload(
                payload,
                artifact,
                projection,
                if_none_match,
                accept_encoding,
            )
        cached_artifact = get_network_graph_binary_artifact_metadata(
            projection,
            exclusion=projection_artifact_exclusion(session, projection=projection),
            include_labels=include_labels,
            color_property=color_property,
        )
        if (
            cached_artifact is not None
            and _artifact_body_if_present(cached_artifact, tenant_id=projection.tenant_id)
            is not None
            and _etag_matches(
                if_none_match,
                str(cached_artifact["sha256"]),
            )
        ):
            return _binary_response_payload(
                b"",
                cached_artifact,
                projection,
                if_none_match,
                accept_encoding,
            )
        cached_body = _artifact_body_if_present(cached_artifact, tenant_id=projection.tenant_id)
        if cached_body is None:
            # Full packing/upload is worker work. Persist the exact requested
            # shape so a colour variant cannot be queued forever behind a
            # generic projection recompute.
            artifact_request = enqueue_network_graph_artifact_request(
                session,
                project=project,
                projection=projection,
                variant="full",
                include_labels=include_labels,
                color_property=color_property,
                space=SPACE_PROJECTION,
                max_nodes=None,
                max_edges=None,
                bbox=None,
                filters=None,
                output_unregistered=True,
            )
            graph_projection = _network_projection_meta(
                session,
                project_id=project.id,
                tenant_id=project.tenant_id,
                projection=projection,
                status=projection_status,
                current_signature=current_signature,
                can_recompute=can_recompute,
            )
            graph_projection["artifact_request"] = artifact_request_metadata(artifact_request)
            session.commit()
            return _binary_preparing_response(
                {
                    "message": _PROJECTION_PREPARING_MESSAGE,
                    "graph_projection": graph_projection,
                }
            )
        payload, artifact, projection = _current_binary_artifact_from_cache(
            session,
            projection=projection,
            include_labels=include_labels,
            color_property=color_property,
        )
        # Commit inside the session block so newly built metadata is retained.
        session.commit()
        return _binary_response_payload(
            payload,
            artifact,
            projection,
            if_none_match,
            accept_encoding,
        )


def _build_tenant_scoped_binary_graph_response(
    tenant_id: uuid.UUID | None,
    *args,
):
    """Build and cache a graph artifact under its authorized project tenant."""
    with tenant_scope(tenant_id), binary_project_read_scope(args[0], args[1]):
        return _build_binary_graph_response(*args)
