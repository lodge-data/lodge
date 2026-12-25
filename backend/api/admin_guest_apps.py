"""Choose which hosted apps a guest may open.

    POST   /admin/guests/{guest_id}/apps                    grant an app
    DELETE /admin/guests/{guest_id}/apps/{app_workspace_id} take it away

A guest signs in only to the ``guest_link`` apps they were granted
(``backend.modules.guests.app_grants``); inviting a guest to an app grants it
too. Taking an app away ends the guest's sessions on it at once. Both routes
need ``tenant.user.manage``, answer the guest as the guest routes do, and are
audited.
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from sqlmodel import col, select

from backend.api.admin_guests import _MANAGE, _audit, _guest_or_404, _send
from backend.api.admin_guests_models import GuestAppGrantBody, read_guest
from backend.api.deps import get_session, parse_actor
from backend.core.auth.base import AuthUser
from backend.models.workspaces.app import AppWorkspace
from backend.models.workspaces.public_app_access import PublicAppAccessPolicy
from backend.modules.guests.app_grants import grant_app, remove_app
from backend.modules.public_apps.access import ACCESS_GUEST_LINK

router = APIRouter(prefix="/admin/guests", tags=["admin", "guests"])

NOT_A_GUEST_APP = "That app does not sign guests in by emailed link."


@router.post("/{guest_id}/apps", status_code=status.HTTP_201_CREATED)
def grant_guest_app(
    guest_id: uuid.UUID, body: GuestAppGrantBody, user: AuthUser = Depends(_MANAGE)
) -> dict[str, Any]:
    with get_session() as session:
        guest = _guest_or_404(session, guest_id)
        workspace = session.get(AppWorkspace, body.app_workspace_id)
        mode = session.scalar(
            select(PublicAppAccessPolicy.mode).where(
                col(PublicAppAccessPolicy.app_workspace_id) == body.app_workspace_id
            )
        )
        if (
            workspace is None
            or workspace.archived_at is not None
            or workspace.tenant_id != guest.tenant_id
            or mode != ACCESS_GUEST_LINK
        ):
            raise HTTPException(status_code=409, detail=NOT_A_GUEST_APP)
        if body.send_link:
            if guest.status == "suspended":
                raise HTTPException(status_code=409, detail="This guest is suspended.")
            # Grants the app as part of the invitation.
            _send(session, user, guest, body.app_workspace_id)
        elif grant_app(
            session,
            guest=guest,
            app_workspace_id=body.app_workspace_id,
            granted_by=parse_actor(user),
        ):
            _audit(session, user, "app_granted", guest, app_workspace_id=str(workspace.id))
        session.commit()
        return read_guest(session, guest)


@router.delete("/{guest_id}/apps/{app_workspace_id}")
def remove_guest_app(
    guest_id: uuid.UUID, app_workspace_id: uuid.UUID, user: AuthUser = Depends(_MANAGE)
) -> dict[str, Any]:
    with get_session() as session:
        guest = _guest_or_404(session, guest_id)
        if not remove_app(session, guest=guest, app_workspace_id=app_workspace_id):
            raise HTTPException(status_code=404, detail="This guest does not have that app.")
        _audit(session, user, "app_removed", guest, app_workspace_id=str(app_workspace_id))
        session.commit()
        return read_guest(session, guest)


__all__ = ["router"]
