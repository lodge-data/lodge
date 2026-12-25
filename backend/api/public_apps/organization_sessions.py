"""Exchange a member's Lodge session for one hosted app's credential.

    POST /api/public-app-sessions   {"link": "<hosted link>"}

A hosted app can authenticate members of its own tenant as themselves. The
hosted page calls this signed-in route on its
own host with the member's Lodge session cookie, and receives a short-lived
credential it sends to the public routes (which never read a Lodge
credential). See ``backend.modules.public_apps.viewer_sessions``.

Every refusal is the same 404 an unknown link gets, so the route never
confirms that a link exists to someone who may not use it: no usable link,
a caller who is not a person with a full Lodge session in the app's
tenant (or is on another tenant's domain), and an app its own access rules
hide from this member (as a denied workspace is everywhere else).
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field

from backend.api.auth import get_current_user
from backend.api.deps import get_session
from backend.api.public_apps.access_settings import SecretSafeRoute
from backend.api.public_apps.scope import PublicAppRequest, resolve_scope
from backend.core.auth.base import AuthUser
from backend.core.enterprise_hooks import request_host
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.access.users import User
from backend.modules.public_apps import PublicAppScope, PublicAppUnavailable
from backend.modules.public_apps.availability import workspace_is_visible
from backend.modules.public_apps.viewer_sessions import (
    active_member,
    canonical_host,
    issue_viewer_session,
    member_viewer,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/public-app-sessions", tags=["public-apps"], route_class=SecretSafeRoute)

APP_UNAVAILABLE = "This app is not available."


class PublicAppViewerSessionRequest(BaseModel):
    model_config = {"extra": "forbid"}

    link: str = Field(min_length=1, max_length=128)


class PublicAppViewerSessionIssued(BaseModel):
    credential: str
    expires_at: datetime


def _not_found() -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=APP_UNAVAILABLE)


def _member_may_open(scope: PublicAppScope, member: User, link: str) -> bool:
    """Whether the app's own access rules show the app to ``member``.

    Decided by row security inside the member's read scope, exactly as the
    public routes decide it for every later read.
    """
    app = PublicAppRequest(scope=scope, token=link, viewer=member_viewer(member, None, scope))
    with app.read_scope(), get_session() as visibility:
        return workspace_is_visible(visibility, scope)


@router.post("", response_model=PublicAppViewerSessionIssued)
def issue_public_app_viewer_session(
    body: PublicAppViewerSessionRequest,
    request: Request,
    user: AuthUser = Depends(get_current_user),
) -> PublicAppViewerSessionIssued:
    try:
        # Resolved like a public request, before any tenant applies; the
        # caller's tenant is compared explicitly below.
        with tenant_scope(None):
            scope = resolve_scope(body.link)
    except PublicAppUnavailable as exc:
        raise _not_found() from exc
    # The cross-tenant gate in get_current_user already ties the caller to the
    # custom domain's tenant, so comparing with the app's tenant suffices.
    if (
        scope.app_workspace_id is None
        or scope.tenant_id is None
        or user.principal_kind != "user"
        or user.public_app_viewer
        or user.granted_scopes is not None
        or user.granted_project_ids is not None
        or user.api_key_id is not None
        or user.force_password_change
        or not (
            (user.tenant_id is not None and uuid.UUID(str(user.tenant_id)) == scope.tenant_id)
            or (user.is_admin and user.tenant_id is None)
        )
    ):
        raise _not_found()
    host = canonical_host(request_host(request))
    if host is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Missing host")

    user_id = uuid.UUID(user.user_id)
    with get_session() as session, tenant_scope(scope.tenant_id):
        member = active_member(session, user_id=user_id, scope=scope)
        if member is None or not _member_may_open(scope, member, body.link):
            raise _not_found()

        credential, row = issue_viewer_session(session, scope=scope, user_id=user_id, host=host)
        expires_at = row.expires_at
        session.commit()
    logger.info(
        "issued member app credential publication=%s user=%s",
        scope.publication_id,
        user_id,
    )
    return PublicAppViewerSessionIssued(credential=credential, expires_at=expires_at)


__all__ = ["router"]
