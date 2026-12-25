"""Read routes for spreadsheet workspaces."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlmodel import col, select

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    verify_asset_capability,
    verify_project_capability,
    verify_project_export_controls,
)
from backend.api.spreadsheet_workspace.helpers import _read_spreadsheet_workspace
from backend.core.auth.base import AuthUser
from backend.models.projects.projects import Project
from backend.models.tables.spreadsheets import SpreadsheetWorkspace, SpreadsheetWorkspaceRead
from backend.modules.assets import AssetKind

router = APIRouter()


@router.get("", response_model=list[SpreadsheetWorkspaceRead])
def list_spreadsheet_workspaces(
    project_id: uuid.UUID = Query(...),
    include_archived: bool = Query(default=False),
    source_document_id: uuid.UUID | None = Query(default=None),
    user: AuthUser = Depends(get_current_user),
) -> list[SpreadsheetWorkspaceRead]:
    with get_session() as s:
        verify_project_capability(s, project_id, user, "asset.read.metadata")
        if s.get(Project, project_id) is None:
            raise HTTPException(status_code=404, detail="Project not found")
        verify_project_export_controls(
            s,
            project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_METADATA,
        )
        stmt = select(SpreadsheetWorkspace).where(SpreadsheetWorkspace.project_id == project_id)
        if not include_archived:
            stmt = stmt.where(col(SpreadsheetWorkspace.archived_at).is_(None))
        if source_document_id is not None:
            stmt = stmt.where(SpreadsheetWorkspace.source_document_id == source_document_id)
        stmt = stmt.order_by(col(SpreadsheetWorkspace.updated_at).desc())
        rows = s.scalars(stmt).all()
        return [_read_spreadsheet_workspace(r) for r in rows]


@router.get(
    "/{workspace_id}",
    response_model=SpreadsheetWorkspaceRead,
)
def get_spreadsheet_workspace(
    workspace_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> SpreadsheetWorkspaceRead:
    with get_session() as s:
        row = s.get(SpreadsheetWorkspace, workspace_id)
        if row is None:
            raise HTTPException(status_code=404, detail="Spreadsheet workspace not found")
        verify_asset_capability(
            s,
            project_id=row.project_id,
            asset_kind=AssetKind.SPREADSHEET_WORKSPACE,
            asset_id=row.id,
            user=user,
            required_capability="asset.read.metadata",
            detail="Spreadsheet workspace not found",
        )
        verify_project_export_controls(
            s,
            row.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_METADATA,
        )
        return _read_spreadsheet_workspace(row)


__all__ = ["get_spreadsheet_workspace", "list_spreadsheet_workspaces", "router"]
