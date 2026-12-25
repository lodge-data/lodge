"""Who is using a published app, and which sites may frame it.

``GET /public-apps/{token}/viewer`` tells an app who its viewer is: the verified
subject and the token claims the publication lets it read, the guest behind
them, the data keys they hold, the record that represents them and every linked
record they may read, which declared tiles are theirs, and, for a guardian, the
minors they may consent for. An anyone-with-the-link app has no one
(``signed_in: false``); an administrator viewing the app as someone gets that
subject's readable linked records. The answer is one person's, so no cache may
keep it.

``GET /public-apps/frame-ancestors`` is nginx's subrequest for the hosted page
``/a/<link>``: it names the extra origins that may frame that page (a signed-in
publication's embed origins), which nginx appends to the page's
``frame-ancestors``. It always answers 204, so an unknown or revoked link gets
the default frame policy rather than an error page.
"""

from __future__ import annotations

import asyncio
import re
import uuid
from typing import Any

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from backend.api.access.linked_records import LinkedRecord, readable_linked_records
from backend.api.deps import get_session
from backend.api.public_apps.scope import (
    VIEWER_PRIVATE_HEADERS,
    PublicAppRequest,
    admitted_public_app,
)
from backend.modules.guests.viewer_state import viewer_state
from backend.modules.permissions.view_as.linked_records import own_linked_entity_ids
from backend.modules.public_apps.access_values import EMBED_ORIGIN
from backend.modules.public_apps.service import publication_embed_origins
from backend.modules.public_apps.tiles import visible_tiles

router = APIRouter(prefix="/public-apps", tags=["public-apps"])

#: The header nginx's subrequest carries the page's own request URI in.
ORIGINAL_URI_HEADER = "X-Original-URI"
#: The header the frame policy answers in, appended to ``frame-ancestors``.
FRAME_ANCESTORS_HEADER = "X-Lodge-Frame-Ancestors"
_PAGE_URI = re.compile(r"^/a/(exapp_[0-9a-f]{48})(?:[/?#]|$)")


class ViewerKey(BaseModel):
    dimension: str
    dimension_name: str
    #: ``scope`` for a data key, ``marking`` for a clearance.
    kind: str
    #: ``None`` when the viewer holds the whole dimension.
    value: str | None = None
    name: str | None = None
    whole_dimension: bool = False


class ViewerGuest(BaseModel):
    id: str
    display_name: str
    email: str | None = None
    is_minor: bool = False
    #: ``identity_provider`` or ``sign_in_link``.
    method: str


class ViewerUser(BaseModel):
    id: str
    display_name: str
    email: str | None = None


class ViewerLinkedRecord(BaseModel):
    entity_id: str
    entity_type: str | None = None
    name: str | None = None


class ViewerDependent(BaseModel):
    guest_id: str
    name: str
    relationship: str
    consent_given: bool


class PublicAppViewer(BaseModel):
    """The viewer of a published app, as the app may know them."""

    signed_in: bool
    #: The verified ``sub`` of the user's token (the guest id for a Lodge sign-in link).
    subject: str | None = None
    #: The token claims the publication lets the app read.
    claims: dict[str, Any] = {}
    guest: ViewerGuest | None = None
    user: ViewerUser | None = None
    keys: list[ViewerKey] = Field(default_factory=list)
    linked_record: ViewerLinkedRecord | None = None
    #: Every record linked to the viewer that they may read.
    linked_records: list[LinkedRecord] = Field(default_factory=list)
    #: Declared tile ids and whether this viewer holds each one's audience.
    tiles: dict[str, bool] = Field(default_factory=dict)
    #: Minors this guest may consent for.
    dependents: list[ViewerDependent] = Field(default_factory=list)
    #: The other projects the app reads right now (approved by their owners). An app
    #: names one in ``project_id`` to read it.
    source_project_ids: list[uuid.UUID] = Field(default_factory=list)


def _embed_origins(link: str) -> tuple[str, ...]:
    with get_session() as session:
        return publication_embed_origins(session, link)


@router.get(
    "/frame-ancestors",
    status_code=204,
    response_class=Response,
    include_in_schema=False,
)
async def public_app_frame_ancestors(request: Request) -> Response:
    """The origins, besides Lodge's own, that may frame one hosted app page."""

    origins: tuple[str, ...] = ()
    match = _PAGE_URI.match(request.headers.get(ORIGINAL_URI_HEADER, ""))
    if match is not None:
        origins = await asyncio.to_thread(_embed_origins, match.group(1))
    return Response(
        status_code=204,
        # Validated when saved and again here: the value lands in a header.
        headers={
            FRAME_ANCESTORS_HEADER: " ".join(o for o in origins if EMBED_ORIGIN.fullmatch(o)),
            "Cache-Control": "no-store",
        },
    )


def _viewed_linked_records(app: PublicAppRequest) -> list[LinkedRecord]:
    """The readable linked records of the subject an administrator views the app as."""
    project_id = app.scope.project_id
    with app.read_scope(), get_session() as session:
        linked = own_linked_entity_ids(session, project_id)
        return readable_linked_records(session, project_id, app.scope.tenant_id, linked)


def _read_viewer(app: PublicAppRequest) -> PublicAppViewer:
    viewer = app.viewer
    if viewer is None:
        # Nobody signed in: only tiles with no audience are theirs. An
        # administrator viewing the app as someone sees that subject's records.
        return PublicAppViewer(
            signed_in=False,
            source_project_ids=list(app.scope.source_project_ids),
            linked_records=_viewed_linked_records(app) if app.viewing is not None else [],
            tiles=visible_tiles(
                app.scope.tiles,
                keys=set(),
                whole_dimensions=set(),
                linked=False,
                signed_in=False,
            ),
        )
    with app.read_scope(), get_session() as session:
        state = viewer_state(
            session, viewer, project_id=app.scope.project_id, declared_tiles=app.scope.tiles
        )
        linked_records = readable_linked_records(
            session, app.scope.project_id, app.scope.tenant_id, state.linked_entity_ids
        )
    return PublicAppViewer(
        signed_in=True,
        subject=viewer.subject,
        claims=viewer.claims,
        guest=ViewerGuest(
            id=str(viewer.guest_id),
            display_name=viewer.display_name,
            email=viewer.email,
            is_minor=viewer.is_minor,
            method=viewer.method,
        )
        if viewer.guest_id is not None
        else None,
        user=ViewerUser(
            id=str(viewer.user_id), display_name=viewer.display_name, email=viewer.email
        )
        if viewer.user_id
        else None,
        keys=[ViewerKey(**item) for item in state.keys],
        linked_record=ViewerLinkedRecord(**state.linked_record) if state.linked_record else None,
        linked_records=linked_records,
        tiles=state.tiles,
        dependents=[ViewerDependent(**item) for item in state.dependents],
        source_project_ids=list(app.scope.source_project_ids),
    )


@router.get(
    "/{token}/viewer",
    response_model=PublicAppViewer,
    operation_id="public_app_viewer",
)
async def public_app_viewer(app: PublicAppRequest = Depends(admitted_public_app)) -> Response:
    """The viewer of the app, their keys, record and tiles; never cached."""

    body = await asyncio.to_thread(_read_viewer, app)
    return JSONResponse(
        content=body.model_dump(mode="json"),
        headers=VIEWER_PRIVATE_HEADERS,
    )


__all__ = [
    "FRAME_ANCESTORS_HEADER",
    "ORIGINAL_URI_HEADER",
    "PublicAppViewer",
    "router",
]
