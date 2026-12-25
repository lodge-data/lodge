"""Who may open a hosted app's public link, and testing its sign-in settings.

``GET``/``PUT /app-workspaces/{id}/publication/access`` read and set the app's
access policy: members of the app's organization signed in to Lodge (the
default, and what publishing records when no audience was chosen), people sent
a sign-in link, the users the app owner's identity provider signs in, or anyone
with the link. Changing it takes exactly the capabilities publishing takes
(``_require_manage``) and is audited, because switching an app to
anyone-with-the-link releases it as widely as publishing does.

``POST /app-workspaces/{id}/publication/access/test`` derives what a provider
preset fills in, discovers a generic OpenID Connect provider's keys, and fetches
the key set through the egress guard, reporting the key ids found or why they
could not be read. Nothing is saved.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Request

from backend.api.auth import get_current_user
from backend.api.deps import get_session
from backend.api.public_apps.access_settings import (
    PublicAppAccessRead,
    PublicAppAccessTest,
    PublicAppAccessTestResult,
    PublicAppAccessUpdate,
    SecretSafeRoute,
    access_read,
    apply_access_update,
    run_access_test,
)
from backend.api.public_apps.publication_eligibility import require_anonymous_source
from backend.api.public_apps.publishing import _can_manage, _require_manage, _workspace_or_404
from backend.core.auth.base import AuthUser
from backend.models.workspaces.app import AppWorkspace
from backend.modules.assets import AssetKind
from backend.modules.public_apps import live_publication
from backend.modules.public_apps.access import (
    ACCESS_LINK,
    AccessOwner,
    access_policy,
)

router = APIRouter(prefix="/app-workspaces", tags=["app-workspaces"], route_class=SecretSafeRoute)


def _owner(workspace: AppWorkspace) -> AccessOwner:
    return AccessOwner(
        tenant_id=workspace.tenant_id,
        project_id=workspace.project_id,
        app_workspace_id=workspace.id,
    )


@router.get("/{workspace_id}/publication/access", response_model=PublicAppAccessRead)
def get_public_app_access(
    workspace_id: uuid.UUID,
    request: Request,
    user: AuthUser = Depends(get_current_user),
) -> PublicAppAccessRead:
    """The app's access policy, for the people who may change it."""

    with get_session() as session:
        workspace = _workspace_or_404(session, workspace_id)
        if not _can_manage(session, workspace, user, request):
            raise HTTPException(status_code=404, detail="App workspace not found")
        owner = _owner(workspace)
        return access_read(access_policy(session, owner), owner)


@router.put("/{workspace_id}/publication/access", response_model=PublicAppAccessRead)
def update_public_app_access(
    workspace_id: uuid.UUID,
    body: PublicAppAccessUpdate,
    request: Request,
    user: AuthUser = Depends(get_current_user),
) -> PublicAppAccessRead:
    """Set who may open the app's public link. Takes effect on the next request."""

    with get_session() as session:
        workspace = _workspace_or_404(session, workspace_id)
        actor_id = _require_manage(session, workspace, user, request)
        if body.mode == ACCESS_LINK:
            require_anonymous_source(workspace)
        publication = live_publication(session, workspace.id)
        row = apply_access_update(
            session,
            request,
            user=user,
            actor_id=actor_id,
            owner=_owner(workspace),
            body=body,
            target_type=AssetKind.APP_WORKSPACE.value,
            target_id=str(workspace.id),
            audit_details={
                "publication_id": str(publication.id) if publication is not None else None
            },
        )
        session.commit()
        session.refresh(row)
        return access_read(row, _owner(workspace))


@router.post("/{workspace_id}/publication/access/test", response_model=PublicAppAccessTestResult)
def test_public_app_access(
    workspace_id: uuid.UUID,
    body: PublicAppAccessTest,
    request: Request,
    user: AuthUser = Depends(get_current_user),
) -> PublicAppAccessTestResult:
    """Derive and fetch what the settings name, without saving them.

    A plain function, so FastAPI runs it on the threadpool: discovery and the
    key fetch are network calls.
    """

    with get_session() as session:
        workspace = _workspace_or_404(session, workspace_id)
        _require_manage(session, workspace, user, request)
        row = access_policy(session, _owner(workspace))
        stored_secret_set = row is not None and row.shared_secret_encrypted is not None
    return run_access_test(body, stored_secret_set=stored_secret_set)


__all__ = ["router"]
