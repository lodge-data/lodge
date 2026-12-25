"""Authenticate a real person's existing authority for one published app."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass

from fastapi import HTTPException, Path, Request

from backend.api.deps import get_session
from backend.api.public_apps.scope import (
    APP_PATH_DESCRIPTION,
    MAX_QUERY_VALUES,
    NO_STORE_HEADERS,
    PublicAppRequest,
    admission_scopes,
    public_not_found,
    resolve_scope,
    sign_in_required,
)
from backend.core.auth.base import AuthUser
from backend.core.auth.confined_user import project_user_principal
from backend.core.enterprise_hooks import request_host
from backend.core.middleware.resource_metering import admit_public_request
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.projects.projects import Project
from backend.modules.public_apps import PublicAppUnavailable
from backend.modules.public_apps.availability import workspace_is_visible
from backend.modules.public_apps.end_user_auth import bearer_token
from backend.modules.public_apps.viewer_sessions import active_member, organization_viewer


@dataclass(frozen=True)
class PublicAppAction:
    """An authenticated user, confined to the publication's project and Main."""

    app: PublicAppRequest
    user: AuthUser

    @contextmanager
    def action_scope(self) -> Iterator[None]:
        # The read scope binds tenant/Main, this same user's RLS identity,
        # public disclosure, attribution and budgets; route authorization uses
        # the confined user, preserving their live roles rather than Viewer.
        with self.app.read_scope():
            yield


def _authenticate_action(
    token: str, authorization: str | None, host: str | None
) -> PublicAppAction:
    scope = resolve_scope(token)
    credential = bearer_token(authorization)
    with get_session() as session, tenant_scope(scope.tenant_id):
        viewer = organization_viewer(session, scope=scope, credential=credential or "", host=host)
        if viewer is None or viewer.user_id is None:
            raise sign_in_required(scope, presented=authorization is not None)
        member = active_member(session, user_id=viewer.user_id, scope=scope)
        if member is None:
            raise sign_in_required(scope, presented=True)
        project = session.get(Project, scope.project_id)
        if project is None or project.tenant_id != scope.tenant_id:
            raise PublicAppUnavailable("project binding changed")
        actor = project_user_principal(member, project)
    app = PublicAppRequest(scope=scope, token=token, viewer=viewer)
    action = PublicAppAction(app=app, user=actor)
    with action.action_scope(), get_session() as visibility:
        if not workspace_is_visible(visibility, scope):
            raise PublicAppUnavailable("app is not available to this user")
    return action


async def authenticated_public_app_action(
    request: Request, token: str = Path(description=APP_PATH_DESCRIPTION)
) -> PublicAppAction:
    """Admit an app-bound member credential; never read a Lodge cookie or API key.

    The session exchange authenticates Lodge users through the normal login,
    MFA and session gates. Publisher-configured IdP tokens and guest record
    links are read identities, not proof of a Lodge writer's authority.
    """
    if len(request.query_params.multi_items()) > MAX_QUERY_VALUES:
        raise HTTPException(422, "Too many query values.", headers=NO_STORE_HEADERS)
    try:
        action = await asyncio.to_thread(
            _authenticate_action,
            token,
            request.headers.get("authorization"),
            request_host(request),
        )
    except PublicAppUnavailable as exc:
        raise public_not_found() from exc
    await admit_public_request(
        request,
        tenant_id=action.app.scope.tenant_id,
        scopes=admission_scopes(action.app.scope, request, action.app.viewer),
    )
    return action


__all__ = ["PublicAppAction", "authenticated_public_app_action"]
