"""Update route for spreadsheet workspaces."""

from __future__ import annotations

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
from backend.models.assets.provenance_operations import ORIGIN_HUMAN_AUTHORED
from backend.models.tables.spreadsheets import (
    SpreadsheetWorkspace,
    SpreadsheetWorkspaceRead,
    SpreadsheetWorkspaceUpdate,
)
from backend.modules.assets import AssetKind
from backend.modules.project_branches.copy_on_write import ensure_working_copy
from backend.modules.provenance.mutation_gateway import record_asset_state_write

router = APIRouter()


@router.patch(
    "/{workspace_id}",
    response_model=SpreadsheetWorkspaceRead,
)
def update_spreadsheet_workspace(
    workspace_id: uuid.UUID,
    body: SpreadsheetWorkspaceUpdate,
    user: AuthUser = Depends(get_current_user),
) -> SpreadsheetWorkspaceRead:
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

        # Saving a Main-owned workbook while a branch is checked out reached
        # the flush guard and failed as "cannot mutate a Main resource from
        # this branch". Fork first: the provenance record and the realtime
        # workbook reset below both key off the copy's id, not Main's.
        row = ensure_working_copy(
            s,
            row,
            resource_kind=AssetKind.SPREADSHEET_WORKSPACE.value,
            display_name=row.name,
            actor_id=parse_actor(user),
        )

        if body.name is not None:
            row.name = body.name.strip()
        if body.description is not None:
            row.description = body.description.strip() or None
        if body.state_json is not None:
            try:
                next_state = normalize_workbook_bounds(
                    body.state_json,
                    enforce_excel_limits=True,
                    workbook_name=row.name,
                )
            except SpreadsheetWorkbookBoundsError as exc:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail=str(exc),
                ) from exc
            # ``custom.lodge`` carries server-authored
            # cross-filter plumbing (data_table_id + row_ids).
            # Strip any client-supplied value and restore the
            # server's so a hostile member can't spoof a different
            # DataTable's id.
            next_state = _preserve_server_lodge_custom(next_state, row.state_json)
            # Cap the serialized payload so a runaway Univer state
            # flush, or a hostile member, can't push gigabyte
            # blobs into JSONB. The seed + materialize paths both
            # respect fixed row caps; PATCH
            # is the only direct write surface and needs its own
            # bound. Use ``separators`` so the size we charge
            # against is what gets stored, not whitespace-padded.
            _assert_state_json_size(next_state)
            record_asset_state_write(
                s,
                target_kind=AssetKind.SPREADSHEET_WORKSPACE,
                target_id=row.id,
                project_id=row.project_id,
                tenant_id=row.tenant_id,
                actor_id=parse_actor(user),
                operation_type="user_edit",
                tool_name="spreadsheet_workspace.patch",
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
        return _read_spreadsheet_workspace(row)


__all__ = ["router", "update_spreadsheet_workspace"]
