"""HTTP route for the bounded network graph binary artifact."""

from __future__ import annotations

import asyncio
import uuid
from typing import Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response, status

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    verify_project_capability,
    verify_project_export_controls,
)
from backend.api.network.binary_delivery import http_response_for_body
from backend.api.network.graph_binary_params import (
    MAX_CENTER_ENTITIES,
    _resolve_bbox,
    _resolve_space,
    bounded_binary_read_limits,
)
from backend.api.network.graph_binary_service import _build_tenant_scoped_binary_graph_response
from backend.core.auth.base import AuthUser
from backend.core.network.projections.binary import ColorPropertyError
from backend.core.network.projections.binary.window_filters import (
    GEO_WINDOW_MAX_HOPS,
    normalized_geo_window_filters,
)
from backend.core.network.projections.gated_counts import project_has_record_access
from backend.core.network.projections.windows.space import SPACE_LNGLAT, SPACE_PROJECTION
from backend.models.projects.projects import Project
from backend.modules.object_storage.factory import get_object_storage
from backend.modules.ontology.property_filters import parse_property_filters

router = APIRouter()


@router.get("/graph/binary")
async def get_graph_binary(
    project_id: uuid.UUID = Query(...),
    include_labels: bool = Query(default=False),
    overview: bool = Query(default=False),
    ids_only: bool = Query(default=False),
    # Geographic-space filters; relational filtered reads use /network/graph.
    entity_types: Optional[list[str]] = Query(default=None),
    relationship_types: Optional[list[str]] = Query(default=None),
    prop: list[str] = Query(default=[]),
    # Repeat to union server-resolved geographic neighborhoods.
    center_entity_id: list[uuid.UUID] = Query(default=[], max_length=MAX_CENTER_ENTITIES),
    hops: int = Query(default=1, ge=0, le=GEO_WINDOW_MAX_HOPS),
    max_nodes: int | None = Query(default=None, ge=1, le=100_000),
    max_edges: int | None = Query(default=None, ge=1, le=200_000),
    # Required for geographic space; unused by relational global top-N.
    min_x: float | None = Query(default=None),
    min_y: float | None = Query(default=None),
    max_x: float | None = Query(default=None),
    max_y: float | None = Query(default=None),
    space: str = Query(default=SPACE_PROJECTION),
    # Declared property packed into the artifact and therefore its cache identity.
    color_property: str | None = Query(default=None),
    if_none_match: str | None = Header(default=None),
    accept_encoding: str | None = Header(default=None),
    user: AuthUser = Depends(get_current_user),
) -> Response:
    """Get the fresh graph projection as a packed render artifact."""
    coordinate_space = _resolve_space(space)
    try:
        parse_property_filters(prop)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
    filters = normalized_geo_window_filters(
        entity_types=entity_types,
        relationship_types=relationship_types,
        prop=prop,
        center_entity_ids=[str(c) for c in center_entity_id],
        hops=hops,
    )
    if filters is not None and coordinate_space != SPACE_LNGLAT:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=(
                "entity_types, relationship_types, prop and center_entity_id "
                "apply only to the lnglat space; the projection space serves "
                "filtered reads from /network/graph"
            ),
        )
    if color_property is not None and not color_property.strip():
        # ``?color_property=`` is a request for a property with no name. It is
        # refused rather than read as "no property": a client that built the
        # parameter from an empty selection would otherwise be handed an
        # uncoloured artifact and draw it as though it were coloured.
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="color_property must name a property",
        )
    if color_property is not None and (overview or ids_only):
        # Overview nodes are server-side aggregates and the id map carries
        # identifiers only, so neither has a per-entity value to colour by.
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="overview and ids_only artifacts carry no colour property",
        )
    if coordinate_space == SPACE_LNGLAT and (overview or ids_only):
        # Both are built by relational packers over force-layout coordinates.
        # Serving one under a geographic request would put layout positions on
        # a map, which is the silently-wrong-map failure, so it is refused.
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="overview and ids_only artifacts exist only in the projection space",
        )
    bbox = _resolve_bbox(
        space=coordinate_space,
        min_x=min_x,
        min_y=min_y,
        max_x=max_x,
        max_y=max_y,
    )
    max_nodes, max_edges = bounded_binary_read_limits(
        overview=overview,
        ids_only=ids_only,
        max_nodes=max_nodes,
        max_edges=max_edges,
    )

    def authorize() -> tuple[frozenset[str], uuid.UUID | None]:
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
            if (
                filters is not None
                and filters.prop
                and project_has_record_access(session, project_id)
            ):
                # A packed artifact is shared by every reader, and a property
                # filter would choose its members by values some reader may
                # not see. The per-request window reads under the caller.
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=(
                        "Property-filtered packed graphs are unavailable for a project "
                        "with access restrictions; use /network/graph"
                    ),
                )
            return authz.capabilities, project.tenant_id

    capabilities, tenant_id = await asyncio.to_thread(authorize)

    try:
        payload, headers, response_status = await asyncio.to_thread(
            _build_tenant_scoped_binary_graph_response,
            tenant_id,
            project_id,
            capabilities,
            include_labels,
            overview,
            ids_only,
            max_nodes,
            max_edges,
            if_none_match,
            accept_encoding,
            coordinate_space,
            bbox,
            color_property,
            filters,
        )
    except ColorPropertyError as exc:
        # One catch for every refusal the encoder can raise -- undeclared,
        # conflicting declared types, geometry. Validating the name a second
        # time before dispatch would be a second copy of the rules to keep in
        # agreement with this one.
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=exc.message,
        ) from exc
    return http_response_for_body(
        payload,
        status_code=response_status,
        media_type=(
            "application/json"
            if response_status == status.HTTP_202_ACCEPTED
            else "application/octet-stream"
        ),
        headers=headers,
        storage=get_object_storage(),
    )
