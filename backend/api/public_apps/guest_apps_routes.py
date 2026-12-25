"""A signed-in guest's other apps: the list on their Apps page, and opening one.

* ``GET /public-apps/{link}/guest/apps`` lists the apps the guest behind this
  request's session may open (``app_directory.guest_apps``), with the name of
  their organization.
* ``POST /public-apps/{link}/guest/open`` opens one of them: it answers a
  session for that app, opened from this one
  (``sessions.open_granted_app_session``). The new session keeps this one's
  sign-in method and never outlives it.

Both need a guest's own Lodge-issued session on this app. Anyone else, a guest
asking for an app they were not granted, and a link that does not open an app
for this guest all get the same 404.
"""

from __future__ import annotations

import asyncio
import uuid

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from backend.api.public_apps.app_directory import guest_app, guest_apps, organization_name
from backend.api.public_apps.guest_routes import GuestSessionIssued
from backend.api.public_apps.scope import (
    NO_STORE_HEADERS,
    PublicAppRequest,
    admitted_public_app,
    public_not_found,
)
from backend.core.db.session import get_session
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ops.audit_log import record_event
from backend.models.access.guests import Guest, GuestSession
from backend.modules.guests.app_grants import AppNotGranted
from backend.modules.guests.sessions import open_granted_app_session
from backend.modules.guests.viewer import AppViewer

router = APIRouter(prefix="/public-apps", tags=["public-apps"])


class GuestAppItem(BaseModel):
    name: str
    description: str | None
    #: The app's hosted link.
    link: str
    #: A ``data:image/`` URL, or ``None``.
    logo: str | None


class GuestAppsRead(BaseModel):
    organization: str
    display_name: str
    email: str | None
    apps: list[GuestAppItem]


class GuestOpenRequest(BaseModel):
    model_config = {"extra": "forbid"}

    #: The hosted link of the app to open.
    link: str = Field(min_length=1, max_length=128)


def _signed_in_guest(app: PublicAppRequest) -> tuple[AppViewer, uuid.UUID, uuid.UUID]:
    """The guest behind this request's own Lodge-issued session, their id and tenant."""

    viewer = app.viewer
    tenant_id = app.scope.tenant_id
    if viewer is None or viewer.guest_id is None or viewer.session_id is None or tenant_id is None:
        raise public_not_found()
    return viewer, viewer.guest_id, tenant_id


def _list(app: PublicAppRequest) -> GuestAppsRead:
    viewer, guest_id, tenant_id = _signed_in_guest(app)
    apps = guest_apps(tenant_id=tenant_id, guest_id=guest_id, viewer=viewer)
    return GuestAppsRead(
        organization=organization_name(tenant_id) or "",
        display_name=viewer.display_name,
        email=viewer.email,
        apps=[
            GuestAppItem(
                name=item.name, description=item.description, link=item.link, logo=item.logo
            )
            for item in apps
        ],
    )


@router.get(
    "/{token}/guest/apps",
    response_model=GuestAppsRead,
    operation_id="public_app_guest_apps",
)
async def list_guest_apps(app: PublicAppRequest = Depends(admitted_public_app)) -> JSONResponse:
    """The apps the signed-in guest may open."""

    listed = await asyncio.to_thread(_list, app)
    return JSONResponse(listed.model_dump(mode="json"), headers=NO_STORE_HEADERS)


def _open(app: PublicAppRequest, target: str) -> GuestSessionIssued:
    viewer, guest_id, tenant_id = _signed_in_guest(app)
    # Only an app on the guest's own list opens: granted, live, and admitting them.
    chosen = guest_app(tenant_id=tenant_id, guest_id=guest_id, viewer=viewer, link=target)
    if chosen is None:
        raise public_not_found()
    with get_session() as session, tenant_scope(tenant_id):
        guest = session.get(Guest, guest_id)
        from_session = session.get(GuestSession, viewer.session_id)
        if guest is None or from_session is None:
            raise public_not_found()
        try:
            issued = open_granted_app_session(
                session,
                guest=guest,
                from_session=from_session,
                app_workspace_id=chosen.app_workspace_id,
            )
        except AppNotGranted:
            session.rollback()
            raise public_not_found() from None
        record_event(
            session=session,
            event_type="guest.app_opened",
            target_type="guest",
            target_id=str(guest.id),
            details={
                "app_workspace_id": str(chosen.app_workspace_id),
                "from_app_workspace_id": str(from_session.app_workspace_id),
            },
        )
        session.commit()
    return GuestSessionIssued(
        session=issued.credential,
        expires_at=issued.expires_at,
        renewable_until=issued.renewable_until,
    )


@router.post(
    "/{token}/guest/open",
    response_model=GuestSessionIssued,
    operation_id="public_app_guest_open",
)
async def open_guest_app(
    body: GuestOpenRequest, app: PublicAppRequest = Depends(admitted_public_app)
) -> JSONResponse:
    """A session on another app the signed-in guest may open."""

    issued = await asyncio.to_thread(_open, app, body.link)
    return JSONResponse(issued.model_dump(mode="json"), headers=NO_STORE_HEADERS)


__all__ = ["router"]
