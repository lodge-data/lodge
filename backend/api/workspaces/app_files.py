"""Single-file read of an app workspace, so an agent need not fetch the whole bundle."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    verify_asset_capability,
    verify_project_export_controls,
)
from backend.core.auth.base import AuthUser
from backend.core.ontology.branch_scope import visible_scoped_row_or_none
from backend.models.workspaces.app import AppWorkspace, AppWorkspaceFileRead
from backend.models.workspaces.app_contracts import validate_source_path
from backend.modules.assets import AssetKind

router = APIRouter(prefix="/app-workspaces", tags=["app-workspaces"])


@router.get("/{workspace_id}/files", response_model=AppWorkspaceFileRead)
def get_workspace_file(
    workspace_id: uuid.UUID,
    path: str = Query(..., description="Source path relative to the workspace root."),
    user: AuthUser = Depends(get_current_user),
) -> AppWorkspaceFileRead:
    """One source file at the current revision, gated exactly like the full read."""

    try:
        source_path = validate_source_path(path)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc
    with get_session() as session:
        row = visible_scoped_row_or_none(session, AppWorkspace, workspace_id)
        if row is None:
            raise HTTPException(status_code=404, detail="App workspace not found")
        verify_asset_capability(
            session,
            project_id=row.project_id,
            asset_kind=AssetKind.APP_WORKSPACE,
            asset_id=row.id,
            user=user,
            required_capability="app.read",
        )
        verify_project_export_controls(
            session,
            row.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
        )
        content = row.source_files.get(source_path)
        if content is None:
            raise HTTPException(status_code=404, detail=f"Source file not found: {source_path}")
        # The addressed id, not the branch working copy's own: see app._read.
        return AppWorkspaceFileRead(
            workspace_id=workspace_id, revision=row.revision, path=source_path, content=content
        )


__all__ = ["router"]
