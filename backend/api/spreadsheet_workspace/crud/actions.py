"""Workbook action route for spreadsheet workspaces."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import Field

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    parse_actor,
    verify_asset_capability,
    verify_project_export_controls,
)
from backend.api.response_docs import OpenResponse, documented
from backend.api.spreadsheet_workspace.helpers import (
    _assert_state_json_size,
    _preserve_server_lodge_custom,
    _read_spreadsheet_workspace,
    _reset_realtime_workbook,
)
from backend.core.auth.base import AuthUser
from backend.core.ontology.branch_scope import visible_scoped_row_or_none
from backend.core.spreadsheets.workbook import (
    SpreadsheetWorkbookBoundsError,
    normalize_workbook_bounds,
)
from backend.core.spreadsheets.workbook_action_budget import validate_workbook_action_shape
from backend.core.spreadsheets.workbook_actions import (
    SpreadsheetActionError,
    SpreadsheetWorkbookActionService,
)
from backend.models.assets.provenance_operations import ORIGIN_HUMAN_AUTHORED
from backend.models.tables.spreadsheets import SpreadsheetWorkspace, SpreadsheetWorkspaceRead
from backend.modules.assets import AssetKind
from backend.modules.project_branches.copy_on_write import ensure_working_copy
from backend.modules.provenance.mutation_gateway import record_asset_state_write

router = APIRouter()


class SpreadsheetActionApplied(OpenResponse):
    """Result of one workbook action.

    Actions add their own keys beside these (for example the created sheet
    or chart), so the object is open.
    """

    workspace_id: uuid.UUID
    applied_action: str
    affected_sheets: list[str]
    state_version: int
    warnings: list[str]
    state_json: dict[str, Any] = Field(description="Workbook state after the action.")
    workspace: SpreadsheetWorkspaceRead


@router.post(
    "/{workspace_id}/actions",
    status_code=status.HTTP_200_OK,
    response_model=documented(SpreadsheetActionApplied),
)
def apply_spreadsheet_workspace_action(
    workspace_id: uuid.UUID,
    body: dict[str, Any],
    user: AuthUser = Depends(get_current_user),
) -> dict[str, Any]:
    """Apply a validated workbook action and fence the realtime Y.Doc.

    This is the human/UI mirror of ``control_spreadsheet_workspace``:
    both surfaces go through ``SpreadsheetWorkbookActionService`` so
    sheet/range validation, cached formula enforcement, chart metadata,
    pivots, and technical indicators cannot diverge.
    """
    if not isinstance(body, dict):
        raise HTTPException(status_code=422, detail="action payload must be an object")
    try:
        validate_workbook_action_shape(body)
    except SpreadsheetActionError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    with get_session() as s:
        # Once a branch has forked this workspace the branch copy owns a new
        # id, so a raw get would report the operator's own copy missing.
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
        # Applying an action to a Main-owned workbook while a branch is checked
        # out reached the flush guard and failed as "cannot mutate a Main
        # resource from this branch". Fork before the action service reads the
        # state, so the realtime fence below also targets the copy's id.
        row = ensure_working_copy(
            s,
            row,
            resource_kind=AssetKind.SPREADSHEET_WORKSPACE.value,
            display_name=row.name,
            actor_id=parse_actor(user),
        )
        service = SpreadsheetWorkbookActionService(
            workspace_id=str(row.id),
            workbook_name=row.name,
        )
        try:
            applied = service.apply(row.state_json or {}, body)
            next_state = normalize_workbook_bounds(
                applied.state_json,
                enforce_excel_limits=True,
                workbook_name=row.name,
            )
        except (SpreadsheetActionError, SpreadsheetWorkbookBoundsError) as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(exc),
            ) from exc
        # Same lodge-slot preservation as the PATCH path --
        # actions can mutate ``custom`` so we have to restore the
        # server-authored ``lodge`` slot from the existing row.
        next_state = _preserve_server_lodge_custom(next_state, row.state_json)
        _assert_state_json_size(next_state)
        record_asset_state_write(
            s,
            target_kind=AssetKind.SPREADSHEET_WORKSPACE,
            target_id=row.id,
            project_id=row.project_id,
            tenant_id=row.tenant_id,
            actor_id=parse_actor(user),
            operation_type="user_action",
            tool_name="spreadsheet_workspace.actions",
            unit_key="asset:whole",
            locator={},
            origin_class=ORIGIN_HUMAN_AUTHORED,
        )
        row.state_json = next_state
        _reset_realtime_workbook(
            s,
            row.id,
            next_state,
            actor_id=parse_actor(user),
        )
        s.add(row)
        s.commit()
        s.refresh(row)
        read_model = _read_spreadsheet_workspace(row)
        return {
            **applied.result,
            "state_json": read_model.state_json,
            "workspace": read_model.model_dump(mode="json"),
        }


__all__ = ["apply_spreadsheet_workspace_action", "router"]
