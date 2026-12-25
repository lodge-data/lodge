"""Graph, projection, statistics, and path routes for the network API."""

from __future__ import annotations

import asyncio
import uuid
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy.exc import DBAPIError

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    verify_project_capability,
    verify_project_export_controls,
)
from backend.api.network.basemap import router as basemap_router
from backend.api.network.geo import _build_geo_graph_response
from backend.api.network.geo import router as geo_router
from backend.api.network.geo_alerts import router as geo_alerts_router
from backend.api.network.geo_object_state_history import (
    router as geo_object_state_history_router,
)
from backend.api.network.geo_object_states import router as geo_object_states_router
from backend.api.network.geo_overlays import router as geo_overlays_router
from backend.api.network.geo_raster_overlays import router as geo_raster_overlays_router
from backend.api.network.graph_admin import router as graph_admin_router
from backend.api.network.graph_artifact_requests import (
    router as graph_artifact_requests_router,
)
from backend.api.network.graph_binary_helpers import (
    _binary_response_payload,
    _binary_window_preparing_response_if_worker_active,
    _stale_binary_headers,
)
from backend.api.network.graph_binary_params import (
    MAX_CENTER_ENTITIES,
    _resolve_bbox,
    _resolve_space,
)
from backend.api.network.graph_binary_route import router as graph_binary_router
from backend.api.network.graph_binary_service import _build_binary_graph_response
from backend.api.network.graph_build import (
    GraphQueryControl,
    GraphRequestCancelled,
    _build_graph_response,
)
from backend.api.network.projection_state import (
    _enqueue_projection_recompute,
    _network_projection_meta,
    _projection_status,
)
from backend.api.network.projection_stats import projected_network_stats_response
from backend.api.network.shortest_path import _projected_shortest_path_response
from backend.api.network.site_models import router as site_models_router
from backend.api.network.tiles3d import router as tiles3d_router
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.network.projections.binary.window_filters import (
    GEO_WINDOW_MAX_HOPS,
)
from backend.core.network.projections.windows.space import SPACE_LNGLAT, SPACE_PROJECTION
from backend.models.projects.projects import Project
from backend.modules.ontology.property_filters import (
    build_property_filter_clause,
    parse_property_filters,
)
from backend.modules.ontology.property_values.service import (
    property_definitions_for_project,
)

router = APIRouter()


async def _await_graph_work(
    request: Request,
    work: asyncio.Task[dict],
    query_control: GraphQueryControl,
) -> dict:
    """Cancel blocking PostgreSQL work when its HTTP request disappears."""
    try:
        while True:
            done, _ = await asyncio.wait({work}, timeout=0.1)
            if done:
                return await work
            if await request.is_disconnected():
                query_control.cancel()
                try:
                    await work
                except (DBAPIError, GraphRequestCancelled):
                    pass
                raise HTTPException(status_code=499, detail="Client disconnected")
    except asyncio.CancelledError:
        query_control.cancel()
        raise
    finally:
        query_control.release()


def _build_tenant_scoped_binary_graph_response(tenant_id: uuid.UUID | None, *args):
    """Compatibility seam for internal callers while binary routes are split."""
    with tenant_scope(tenant_id):
        return _build_binary_graph_response(*args)


@router.get("/graph")
async def get_graph(
    request: Request,
    project_id: uuid.UUID = Query(...),
    entity_types: Optional[list[str]] = Query(default=None),
    relationship_types: Optional[list[str]] = Query(default=None),
    prop: list[str] = Query(default=[]),
    min_mention_count: int = Query(default=1, ge=1),
    # The GPU/WebGL renderer draws the precomputed projection at 100K+ nodes
    # via typed arrays, so the old le=5000 cap (sized for the in-browser force
    # sim) was the real bottleneck, not the renderer. The window payload omits
    # the heavy per-node ``properties`` dict (~200 bytes/node), so the full
    # projection can render in one fetch up to ~1M nodes (~200MB JSON). Beyond
    # that, the viewport-windowed/binary path is the lever.
    max_nodes: int = Query(default=500, ge=10, le=1000000),
    max_edges: int = Query(default=20000, ge=0, le=2000000),
    center_entity_id: list[uuid.UUID] = Query(default=[], max_length=MAX_CENTER_ENTITIES),
    hops: int = Query(default=1, ge=0, le=GEO_WINDOW_MAX_HOPS),
    # Viewport bounding box. In the projection space these are layout
    # coordinates; in ``lnglat`` they are longitudes and latitudes. When all
    # four are present the window is the top ``max_nodes`` by importance
    # INSIDE the box, so the client can stream a graph larger than
    # ``max_nodes`` by panning/zooming.
    min_x: Optional[float] = Query(default=None),
    min_y: Optional[float] = Query(default=None),
    max_x: Optional[float] = Query(default=None),
    max_y: Optional[float] = Query(default=None),
    # Which coordinates the window is read through. Never inferred from the
    # presence of a bbox: serving force-layout coordinates to a pane that
    # asked for a map is exactly the failure the token exists to prevent.
    space: str = Query(default=SPACE_PROJECTION),
    compact: bool = Query(default=False),
    tile: bool = Query(default=False),
    include_totals: bool = Query(
        default=True,
        description="For projection windows, omit project totals and community count when false.",
    ),
    user: AuthUser = Depends(get_current_user),
) -> dict:
    """Get the project's entity graph for visualization."""
    try:
        property_filters = parse_property_filters(prop)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
    coordinate_space = _resolve_space(space)
    if not include_totals and coordinate_space != SPACE_PROJECTION:
        raise HTTPException(
            status_code=422, detail="include_totals=false requires projection space"
        )
    if coordinate_space == SPACE_LNGLAT and center_entity_id:
        # A focus expansion is a graph-distance question. Answering it in a
        # map pane returns nodes outside the viewport with nowhere honest to
        # draw them, so it is a 422 rather than a silently ignored parameter.
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="center_entity_id is not supported in the geographic space",
        )
    bbox = _resolve_bbox(
        space=coordinate_space,
        min_x=min_x,
        min_y=min_y,
        max_x=max_x,
        max_y=max_y,
    )
    with get_session() as session:
        authz = verify_project_capability(session, project_id, user, "ontology.data.read")
        verify_project_export_controls(
            session,
            project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
        )
        if property_filters:
            # Validate typed values (number/date bounds) here so a bad value
            # is a deterministic 422 instead of failing inside the window
            # builder thread.
            project = session.get(Project, project_id)
            if project is None:
                raise HTTPException(status_code=404, detail="Project not found")
            definitions_by_name = property_definitions_for_project(
                session,
                tenant_id=project.tenant_id,
                project_id=project_id,
            )
            try:
                build_property_filter_clause(
                    property_filters,
                    target="entity",
                    project_id=project_id,
                    tenant_id=project.tenant_id,
                    definitions_by_name=definitions_by_name,
                )
            except ValueError as exc:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail=str(exc),
                ) from exc

    if coordinate_space == SPACE_LNGLAT:
        # A dedicated builder, not a flag on the relational one. The
        # geographic window is node-first over a bounding box and reports a
        # placement block the relational window has no concept of.
        return await asyncio.to_thread(
            _build_geo_graph_response,
            project_id,
            entity_types,
            relationship_types,
            min_mention_count,
            max_nodes,
            max_edges,
            authz.capabilities,
            bbox,
            compact,
            tile,
            property_filters,
        )
    query_control = GraphQueryControl()
    work = asyncio.create_task(
        asyncio.to_thread(
            _build_graph_response,
            project_id,
            entity_types,
            relationship_types,
            min_mention_count,
            max_nodes,
            max_edges,
            center_entity_id,
            hops,
            authz.capabilities,
            bbox,
            compact,
            tile,
            property_filters,
            include_totals=include_totals,
            query_control=query_control,
        )
    )
    return await _await_graph_work(request, work, query_control)


@router.get("/stats")
async def get_stats(
    project_id: uuid.UUID = Query(...),
    entity_types: Optional[list[str]] = Query(default=None),
    relationship_types: Optional[list[str]] = Query(default=None),
    user: AuthUser = Depends(get_current_user),
    community_offset: int = Query(default=0, ge=0),
    community_limit: int = Query(default=100, ge=1, le=1000),
    type_offset: int = Query(default=0, ge=0),
    relationship_type_offset: int = Query(default=0, ge=0),
    type_limit: int = Query(default=100, ge=1, le=1000),
) -> dict:
    """Get global graph statistics for a project."""

    def _compute() -> dict:
        with get_session() as session:
            authz = verify_project_capability(session, project_id, user, "ontology.data.read")
            verify_project_export_controls(
                session,
                project_id,
                user,
                operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
            )
            project = session.get(Project, project_id)
            if project is None:
                raise HTTPException(status_code=404, detail="Project not found")
            if entity_types or relationship_types:
                projection, projection_status, current_signature = _projection_status(
                    session,
                    project_id=project_id,
                    tenant_id=project.tenant_id,
                )
                graph_projection = _network_projection_meta(
                    session,
                    project_id=project_id,
                    tenant_id=project.tenant_id,
                    projection=projection,
                    status="unsupported_filter",
                    current_signature=current_signature,
                    can_recompute="ontology.data.write" in authz.capabilities,
                )
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail={
                        "message": "network stats require an unfiltered fresh graph projection",
                        "graph_projection": graph_projection,
                    },
                )
            projection, projection_status, current_signature = _projection_status(
                session,
                project_id=project_id,
                tenant_id=project.tenant_id,
            )
            if projection is not None and projection_status == "fresh":
                graph_projection = _network_projection_meta(
                    session,
                    project_id=project_id,
                    tenant_id=project.tenant_id,
                    projection=projection,
                    status=projection_status,
                    current_signature=current_signature,
                    can_recompute="ontology.data.write" in authz.capabilities,
                )
                return projected_network_stats_response(
                    session,
                    projection=projection,
                    graph_projection_meta=graph_projection,
                    community_offset=community_offset,
                    community_limit=community_limit,
                    type_offset=type_offset,
                    relationship_type_offset=relationship_type_offset,
                    type_limit=type_limit,
                )
            can_recompute = "ontology.data.write" in authz.capabilities
            execution = (
                _enqueue_projection_recompute(
                    session,
                    project=project,
                    source=f"network_stats_{projection_status}",
                    reader_poll=True,
                )
                if can_recompute
                else None
            )
            graph_projection = _network_projection_meta(
                session,
                project_id=project_id,
                tenant_id=project.tenant_id,
                projection=projection,
                status=projection_status,
                current_signature=current_signature,
                can_recompute=can_recompute,
                execution=execution,
            )
            session.commit()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "message": "network stats require a fresh graph projection",
                    "graph_projection": graph_projection,
                },
            )

    return await asyncio.to_thread(_compute)


@router.get("/shortest-path")
async def get_shortest_path(
    project_id: uuid.UUID = Query(...),
    from_entity_id: uuid.UUID = Query(...),
    to_entity_id: uuid.UUID = Query(...),
    user: AuthUser = Depends(get_current_user),
) -> dict:
    """Find the shortest path between two entities."""

    def _compute() -> dict:
        with get_session() as session:
            authz = verify_project_capability(session, project_id, user, "ontology.data.read")
            verify_project_export_controls(
                session,
                project_id,
                user,
                operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
            )
            project = session.get(Project, project_id)
            tenant_id = project.tenant_id if project is not None else None
            projection, projection_status, _current_signature = _projection_status(
                session,
                project_id=project_id,
                tenant_id=tenant_id,
            )
            if projection is not None and projection_status == "fresh":
                graph_projection = _network_projection_meta(
                    session,
                    project_id=project_id,
                    tenant_id=tenant_id,
                    projection=projection,
                    status=projection_status,
                    current_signature=_current_signature,
                    can_recompute="ontology.data.write" in authz.capabilities,
                )
                response = _projected_shortest_path_response(
                    session,
                    projection=projection,
                    source_id=from_entity_id,
                    target_id=to_entity_id,
                    graph_projection_meta=graph_projection,
                )
                session.commit()
                return response
            can_recompute = "ontology.data.write" in authz.capabilities
            execution = (
                _enqueue_projection_recompute(
                    session,
                    project=project,
                    source=f"network_shortest_path_{projection_status}",
                    reader_poll=True,
                )
                if project is not None and can_recompute
                else None
            )
            graph_projection = _network_projection_meta(
                session,
                project_id=project_id,
                tenant_id=tenant_id,
                projection=projection,
                status=projection_status,
                current_signature=_current_signature,
                can_recompute=can_recompute,
                execution=execution,
            )
            session.commit()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "message": "network shortest path requires a fresh graph projection",
                    "graph_projection": graph_projection,
                },
            )

    return await asyncio.to_thread(_compute)


# The geographic surfaces ride on this module's router rather than being
# mounted separately, so ``/network/geo/...``, ``/network/basemap/...`` and
# ``/network/tiles3d/...`` land under the same prefix and the same tag as the
# graph routes they belong to. Mounted here at the bottom, after every route
# above is registered, so the ordering in the OpenAPI document follows the
# reading order of the code.
router.include_router(geo_router)
router.include_router(graph_binary_router)
router.include_router(graph_artifact_requests_router)
router.include_router(graph_admin_router)
router.include_router(geo_object_states_router)
router.include_router(geo_object_state_history_router)
router.include_router(geo_alerts_router)
router.include_router(basemap_router)
router.include_router(geo_overlays_router)
router.include_router(geo_raster_overlays_router)
router.include_router(tiles3d_router)
router.include_router(site_models_router)

__all__ = [
    "router",
    "_binary_response_payload",
    "_binary_window_preparing_response_if_worker_active",
    "_stale_binary_headers",
]
