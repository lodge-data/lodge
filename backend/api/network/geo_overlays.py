"""Raster overlays for the geographic pane: the catalogue and the tile proxy.

Two kinds share one catalogue. A deployment overlay is a time-indexed tile
raster (precipitation radar) keyed to the replay clock: the deployment names
it (``LODGE_GEO_OVERLAY_<ID>=<provider>``) and a provider is code that knows
the upstream's frame index and tile URLs. A project overlay is one bounded
image the project published (``geo_raster_overlays``), drawn whenever it is
switched on; its routes are in ``geo_raster_overlays``.

THE PROXY SERVES ONLY FRAMES THE PROVIDER'S INDEX NAMED. A tile request
carries a frame token; the token is looked up in the cached index (with one
forced refresh for a token the cache lacks, since the index rolls every ten
minutes) and refused otherwise. So the upstream URL is built from provider
constants and an index-published id, never from request text, and the fixed
provider hosts are the only hosts this route fetches from. Tiles go out with
a public cache lifetime because a frame, once published, never changes.
"""

from __future__ import annotations

import asyncio
import uuid
from collections import OrderedDict
from datetime import datetime
from typing import Annotated, Any, Literal, Optional, Union

from fastapi import APIRouter, Depends, HTTPException, Response, status
from lodge_egress import EgressError, fetch_public_url
from pydantic import BaseModel, ConfigDict, Field

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    verify_project_capability,
    verify_project_export_controls,
)
from backend.config import settings
from backend.config.geo_overlays import GEO_OVERLAY_PROVIDER_RAINVIEWER
from backend.core.auth.base import AuthUser
from backend.core.geo_overlays import rainviewer
from backend.models.projects.projects import Project
from backend.modules.ontology.geo.raster_overlays import (
    RasterOverlayLegend,
    VisibleRasterOverlay,
    visible_raster_overlays,
)

router = APIRouter()

TILE_CACHE_SECONDS = 600
_TILE_MEMORY_CACHE_ENTRIES = 4096
_tile_memory: "OrderedDict[str, bytes]" = OrderedDict()
MAX_CONCURRENT_FETCHES = 8
_fetch_semaphore = asyncio.Semaphore(MAX_CONCURRENT_FETCHES)


class GeoOverlayFrame(BaseModel):
    #: Frame instant, epoch seconds UTC.
    time: int
    #: Opaque frame id the tile template embeds.
    token: str
    #: Whether the frame is a forecast.
    nowcast: bool


#: How strongly a deployment tile overlay is drawn.
TILE_OVERLAY_OPACITY = 0.7


class _GeoOverlayReadBase(BaseModel):
    # Closed, so the generated SDKs can narrow the ``kind`` union exactly.
    model_config = ConfigDict(extra="forbid")

    id: str
    provider: str
    label: str
    #: Attribution markup the pane must show while the overlay is on.
    attribution: str
    opacity: float
    #: Stacking against the zones, which sit at 0: below zero paints under
    #: them; zero and above over them; higher is nearer the viewer.
    draw_order: int
    legend: Optional[RasterOverlayLegend] = None


class GeoTileOverlayRead(_GeoOverlayReadBase):
    """A deployment tile pyramid with replay frames."""

    kind: Literal["tiles"]
    tile_size: int
    max_zoom: int
    #: Tile path template relative to the catalogue's own path, with
    #: ``{token}`` for the frame and the usual ``{z}/{x}/{y}``. The client
    #: joins it onto the overlay prefix it reads under and substitutes the
    #: token it chose.
    tile_template: str
    frames: list[GeoOverlayFrame]


class GeoImageOverlayRead(_GeoOverlayReadBase):
    """One project image laid over ``bounds``, shown whenever it is on."""

    kind: Literal["image"]
    #: The image's path relative to the catalogue's own path; it names the
    #: exact rendition, so it changes whenever the image or its bounds do.
    image_url: str
    #: ``[west, south, east, north]`` in WGS84 degrees.
    bounds: tuple[float, float, float, float]
    entity_id: Optional[uuid.UUID] = None
    updated_at: datetime


GeoOverlayRead = Annotated[
    Union[GeoTileOverlayRead, GeoImageOverlayRead], Field(discriminator="kind")
]


class GeoOverlayCatalog(BaseModel):
    overlays: list[GeoOverlayRead]


def _tile_template(overlay_id: str) -> str:
    """The tile path relative to the catalogue, with no project segment.

    The client joins it onto the overlay prefix it read the catalogue under,
    the same prefix its request guard admits. A published pane reads under a
    placeholder project while the publication pins the real one, so a path
    naming the real project would be refused and the layer would draw nothing.
    """

    return f"{overlay_id}/{{token}}/{{z}}/{{x}}/{{y}}.png"


def project_overlay_read(visible: VisibleRasterOverlay) -> GeoImageOverlayRead:
    overlay = visible.overlay
    return GeoImageOverlayRead(
        kind="image",
        id=overlay.key,
        provider="project",
        label=overlay.label,
        attribution="",
        opacity=overlay.opacity,
        draw_order=overlay.draw_order,
        legend=(RasterOverlayLegend.model_validate(overlay.legend) if overlay.legend else None),
        image_url=f"{overlay.key}/image/{visible.image_version}.png",
        bounds=(overlay.west, overlay.south, overlay.east, overlay.north),
        entity_id=visible.entity_id,
        updated_at=overlay.updated_at,
    )


async def _rainviewer_read(overlay_id: str) -> GeoTileOverlayRead:
    index = await rainviewer.current_index()
    return GeoTileOverlayRead(
        kind="tiles",
        id=overlay_id,
        provider=GEO_OVERLAY_PROVIDER_RAINVIEWER,
        label=rainviewer.LABEL,
        attribution=rainviewer.ATTRIBUTION,
        opacity=TILE_OVERLAY_OPACITY,
        draw_order=0,
        tile_size=rainviewer.TILE_SIZE,
        max_zoom=rainviewer.MAX_ZOOM,
        tile_template=_tile_template(overlay_id),
        frames=[
            GeoOverlayFrame(time=frame.time, token=frame.token, nowcast=frame.nowcast)
            for frame in index.frames
        ],
    )


@router.get("/geo/overlays/{project_id}", response_model=GeoOverlayCatalog)
async def list_geo_overlays(
    project_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> GeoOverlayCatalog:
    """Every overlay this project's map can show: the deployment's tile
    overlays with the frames each currently has, then the project's own
    images the caller may read. An upstream index that cannot be read leaves
    that overlay out rather than failing the catalogue: the pane then offers
    what it can draw, and nothing else. A project overlay whose key matches a
    deployment overlay's id replaces it in this project."""

    def project_overlays() -> list[GeoImageOverlayRead]:
        with get_session() as session:
            verify_project_capability(session, project_id, user, "ontology.data.read")
            verify_project_export_controls(
                session,
                project_id,
                user,
                operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
            )
            project = session.get(Project, project_id)
            if project is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND, detail="Project not found"
                )
            return [
                project_overlay_read(visible)
                for visible in visible_raster_overlays(session, project)
            ]

    owned = await asyncio.to_thread(project_overlays)
    owned_ids = {overlay.id for overlay in owned}
    overlays: list[GeoOverlayRead] = []
    for overlay_id, provider in sorted(settings.geo_overlays.items()):
        if provider != GEO_OVERLAY_PROVIDER_RAINVIEWER or overlay_id in owned_ids:
            continue
        try:
            overlays.append(await _rainviewer_read(overlay_id))
        except (EgressError, ValueError):
            continue
    overlays.extend(owned)
    return GeoOverlayCatalog(overlays=overlays)


@router.get("/geo/overlays/{project_id}/{overlay_id}/{token}/{z}/{x}/{y}.png")
async def get_geo_overlay_tile(
    project_id: uuid.UUID,
    overlay_id: str,
    token: str,
    z: int,
    x: int,
    y: int,
    user: AuthUser = Depends(get_current_user),
) -> Response:
    """One overlay tile, fetched from the provider for a frame its index
    named and cached in memory by identity."""

    # The cheapest rejections first, before the project proof: an unknown
    # overlay or a coordinate outside the pyramid is not a question about
    # this project (the basemap tile route orders its checks the same way).
    provider = settings.geo_overlays.get(overlay_id)
    if provider != GEO_OVERLAY_PROVIDER_RAINVIEWER:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Unknown overlay")
    if not (0 <= z <= rainviewer.MAX_ZOOM) or not (0 <= x < 2**z) or not (0 <= y < 2**z):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Tile outside the pyramid"
        )

    def authorize() -> None:
        with get_session() as session:
            verify_project_capability(session, project_id, user, "ontology.data.read")
            verify_project_export_controls(
                session,
                project_id,
                user,
                operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
            )
            if session.get(Project, project_id) is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND, detail="Project not found"
                )

    await asyncio.to_thread(authorize)
    index = await rainviewer.current_index()
    frame = index.frame(token)
    if frame is None:
        # The index rolls every ten minutes; a client holding a token from
        # a moment ago deserves one refresh before a refusal.
        index = await rainviewer.current_index(force=True)
        frame = index.frame(token)
    if frame is None:
        raise HTTPException(status_code=status.HTTP_410_GONE, detail="Frame no longer served")
    url = rainviewer.tile_url(index, frame, z, x, y)
    body = _remembered(url)
    if body is None:
        try:
            # A zoom-out is a burst of tiles; the cap keeps a burst from
            # pinning the thread pool or getting this address blocked by a
            # shared public host (the basemap proxy caps for the same reason).
            async with _fetch_semaphore:
                body, content_type = await fetch_public_url(
                    url,
                    timeout_seconds=15.0,
                    max_bytes=2_000_000,
                    headers={"User-Agent": rainviewer.USER_AGENT},
                )
        except EgressError as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY, detail="Overlay tile unavailable"
            ) from exc
        if not content_type.startswith("image/"):
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"overlay host returned {content_type or 'no content type'}",
            )
        _remember(url, body)
    return Response(
        content=body,
        media_type="image/png",
        headers={"Cache-Control": f"public, max-age={TILE_CACHE_SECONDS}"},
    )


def _remembered(url: str) -> Optional[bytes]:
    body = _tile_memory.get(url)
    if body is not None:
        _tile_memory.move_to_end(url)
    return body


def _remember(url: str, body: bytes) -> None:
    _tile_memory[url] = body
    _tile_memory.move_to_end(url)
    while len(_tile_memory) > _TILE_MEMORY_CACHE_ENTRIES:
        _tile_memory.popitem(last=False)


def reset_tile_cache_for_tests() -> None:
    _tile_memory.clear()


__all__: list[Any] = ["router"]
