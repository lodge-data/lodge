"""Delete route for spreadsheet workspaces."""

from __future__ import annotations

import logging
import uuid

from fastapi import APIRouter, Depends, HTTPException, status

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    parse_actor,
    verify_asset_capability,
    verify_project_export_controls,
)
from backend.core.auth.base import AuthUser
from backend.core.ontology.branch_scope import (
    current_project_branch_id,
    visible_scoped_row_or_none,
)
from backend.models.tables.spreadsheets import SpreadsheetWorkspace
from backend.modules.assets import AssetKind
from backend.modules.assets.lifecycle import apply_asset_lifecycle

logger = logging.getLogger(__name__)
router = APIRouter()


@router.delete(
    "/{workspace_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_spreadsheet_workspace(
    workspace_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> None:
    with get_session() as s:
        row = visible_scoped_row_or_none(s, SpreadsheetWorkspace, workspace_id)
        if row is None:
            raise HTTPException(status_code=404, detail="Spreadsheet workspace not found")
        verify_asset_capability(
            s,
            project_id=row.project_id,
            asset_kind=AssetKind.SPREADSHEET_WORKSPACE,
            asset_id=row.id,
            user=user,
            required_capability="asset.write.content",
            detail="Spreadsheet workspace not found",
        )
        verify_project_export_controls(
            s,
            row.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        if current_project_branch_id() is not None:
            # A branch may not physically remove a Main row: the deletion has
            # to be a branch-local fact that merge can promote or discard.
            apply_asset_lifecycle(
                s,
                kind=AssetKind.SPREADSHEET_WORKSPACE,
                asset_id=row.id,
                project_id=row.project_id,
                action="delete",
                actor_id=parse_actor(user),
            )
            s.commit()
            logger.info("Deleted spreadsheet workspace %s in branch", workspace_id)
            return
        s.delete(row)
        s.commit()
        logger.info("Deleted spreadsheet workspace %s", workspace_id)


__all__ = ["delete_spreadsheet_workspace", "router"]
