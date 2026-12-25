"""Governed filesystem-session endpoints for React app workspaces."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Request, status

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    parse_actor,
    verify_asset_capability,
    verify_project_export_controls,
    verify_project_irb_active,
)
from backend.core.auth.base import AuthUser
from backend.core.enterprise_hooks import resolve_request_host_tenant
from backend.core.ontology.branch_scope import visible_scoped_row_or_none
from backend.models.workspaces.app import AppWorkspace, AppWorkspaceRead
from backend.models.workspaces.app_ide import AppIdeSessionRead, AppIdeSessionStatusRead
from backend.modules.app_workspaces.ide_filesystem import AppIdeFilesystemError
from backend.modules.app_workspaces.ide_sessions import (
    AppIdeRuntimeTimeout,
    AppIdeRuntimeUnavailable,
    AppIdeSessionExpired,
    AppIdeSessionNotFound,
    AppIdeSessionStartError,
    create_ide_session,
    get_ide_session,
    ide_session_is_ready,
    renew_ide_session_authorization,
    save_ide_session,
    stop_ide_session,
)
from backend.modules.app_workspaces.private_dependencies import workspace_read
from backend.modules.app_workspaces.service import AppWorkspaceRevisionConflict

router = APIRouter(prefix="/app-workspaces", tags=["app-workspaces"])


def _error_detail(code: str, message: str) -> dict[str, str]:
    return {"code": code, "message": message}


def _workspace(session, workspace_id: uuid.UUID) -> AppWorkspace:
    row = visible_scoped_row_or_none(session, AppWorkspace, workspace_id)
    if row is None or row.archived_at is not None:
        raise HTTPException(status_code=404, detail="App workspace not found")
    return row


def _verify_write_access(
    session,
    *,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID,
    user: AuthUser,
) -> None:
    verify_asset_capability(
        session,
        project_id=project_id,
        asset_kind="app_workspace",
        asset_id=workspace_id,
        user=user,
        required_capability="app.ide.session",
    )
    verify_project_irb_active(
        session,
        project_id,
        operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
    )
    verify_project_export_controls(
        session,
        project_id,
        user,
        operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
    )


def _editor_parent_origin(request: Request, workspace_tenant_id: uuid.UUID | None) -> str | None:
    """The custom domain that will frame the editor, when it is the workspace's tenant's.

    Only a verified domain of the workspace's own tenant may become a frame
    ancestor; anything else keeps the deployment's configured Lodge parent.
    """
    host_tenant = resolve_request_host_tenant(request)
    if host_tenant is None or host_tenant.tenant_id != workspace_tenant_id:
        return None
    return host_tenant.origin


@router.post("/{workspace_id}/ide-sessions", response_model=AppIdeSessionRead)
def create_app_ide_session(
    workspace_id: uuid.UUID,
    request: Request,
    user: AuthUser = Depends(get_current_user),
) -> AppIdeSessionRead:
    with get_session() as session:
        workspace = _workspace(session, workspace_id)
        _verify_write_access(
            session,
            workspace_id=workspace.id,
            project_id=workspace.project_id,
            user=user,
        )
        try:
            launch = create_ide_session(
                session,
                workspace=workspace,
                requested_workspace_id=workspace_id,
                actor_id=parse_actor(user),
                parent_origin=_editor_parent_origin(request, workspace.tenant_id),
            )
        except AppIdeSessionStartError as exc:
            session.commit()
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=_error_detail("app_ide_start_failed", str(exc)),
            ) from exc
        session.commit()
        session.refresh(launch.row)
        return AppIdeSessionRead(
            id=launch.row.id,
            launch_url=launch.launch_url,
            expires_at=launch.row.expires_at,
            workspace_revision=launch.row.workspace_revision,
        )


@router.get(
    "/{workspace_id}/ide-sessions/{session_id}",
    response_model=AppIdeSessionStatusRead,
)
def read_app_ide_session_status(
    workspace_id: uuid.UUID,
    session_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> AppIdeSessionStatusRead:
    with get_session() as session:
        actor_id = parse_actor(user)
        try:
            ide_session = get_ide_session(
                session,
                requested_workspace_id=workspace_id,
                session_id=session_id,
                actor_id=actor_id,
            )
        except AppIdeSessionNotFound as exc:
            raise HTTPException(
                status_code=404,
                detail=_error_detail("app_ide_session_missing", str(exc)),
            ) from exc
        _verify_write_access(
            session,
            workspace_id=workspace_id,
            project_id=ide_session.project_id,
            user=user,
        )
        renew_ide_session_authorization(ide_session)
        session.add(ide_session)
        session.commit()
        return AppIdeSessionStatusRead(
            id=ide_session.id,
            status=ide_session.status,
            sync_status=ide_session.sync_status,
            expires_at=ide_session.expires_at,
            workspace_revision=ide_session.workspace_revision,
            ready=ide_session_is_ready(ide_session),
        )


@router.post(
    "/{workspace_id}/ide-sessions/{session_id}/save",
    response_model=AppWorkspaceRead,
)
def save_app_ide_session(
    workspace_id: uuid.UUID,
    session_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> AppWorkspaceRead:
    with get_session() as session:
        actor_id = parse_actor(user)
        try:
            ide_session = get_ide_session(
                session,
                requested_workspace_id=workspace_id,
                session_id=session_id,
                actor_id=actor_id,
            )
        except AppIdeSessionNotFound as exc:
            raise HTTPException(
                status_code=404,
                detail=_error_detail("app_ide_session_missing", str(exc)),
            ) from exc
        _verify_write_access(
            session,
            workspace_id=workspace_id,
            project_id=ide_session.project_id,
            user=user,
        )
        try:
            workspace = save_ide_session(
                session,
                requested_workspace_id=workspace_id,
                session_id=session_id,
                actor_id=actor_id,
            )
        except AppWorkspaceRevisionConflict as exc:
            session.commit()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=_error_detail("app_ide_revision_conflict", str(exc)),
            ) from exc
        except AppIdeSessionExpired as exc:
            session.commit()
            raise HTTPException(
                status_code=status.HTTP_410_GONE,
                detail=_error_detail("app_ide_session_expired", str(exc)),
            ) from exc
        except AppIdeRuntimeTimeout as exc:
            session.commit()
            raise HTTPException(
                status_code=status.HTTP_504_GATEWAY_TIMEOUT,
                detail=_error_detail("app_ide_runtime_timeout", str(exc)),
            ) from exc
        except AppIdeRuntimeUnavailable as exc:
            session.commit()
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=_error_detail("app_ide_runtime_unavailable", str(exc)),
            ) from exc
        except AppIdeFilesystemError as exc:
            session.commit()
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=_error_detail("app_ide_workspace_invalid", str(exc)),
            ) from exc
        except AppIdeSessionNotFound as exc:
            raise HTTPException(
                status_code=404,
                detail=_error_detail("app_ide_session_missing", str(exc)),
            ) from exc
        session.commit()
        session.refresh(workspace)
        return workspace_read(session, workspace, workspace_id, user)


@router.delete(
    "/{workspace_id}/ide-sessions/{session_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def stop_app_ide_session(
    workspace_id: uuid.UUID,
    session_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> None:
    with get_session() as session:
        actor_id = parse_actor(user)
        try:
            ide_session = get_ide_session(
                session,
                requested_workspace_id=workspace_id,
                session_id=session_id,
                actor_id=actor_id,
            )
        except AppIdeSessionNotFound as exc:
            raise HTTPException(
                status_code=404,
                detail=_error_detail("app_ide_session_missing", str(exc)),
            ) from exc
        _verify_write_access(
            session,
            workspace_id=workspace_id,
            project_id=ide_session.project_id,
            user=user,
        )
        try:
            stop_ide_session(
                session,
                requested_workspace_id=workspace_id,
                session_id=session_id,
                actor_id=actor_id,
            )
        except AppIdeSessionNotFound as exc:
            raise HTTPException(
                status_code=404,
                detail=_error_detail("app_ide_session_missing", str(exc)),
            ) from exc
        session.commit()


__all__ = ["router"]
