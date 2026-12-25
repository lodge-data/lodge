"""Reseed and materialize routes for spreadsheet workspaces."""

from __future__ import annotations

import logging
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
    verify_project_irb_active,
)
from backend.api.response_docs import OpenResponse
from backend.api.spreadsheet_workspace.helpers import (
    _assert_state_json_size,
    _read_spreadsheet_workspace,
    _reset_realtime_workbook,
    _seed_state_from_datatable,
)
from backend.core.auth.base import AuthUser
from backend.core.ontology.branch_scope import visible_scoped_row_or_none
from backend.core.spreadsheets.workbook import (
    SpreadsheetWorkbookBoundsError,
    normalize_workbook_bounds,
)
from backend.core.workspace_materialization.spreadsheet import (
    SpreadsheetWorkspaceCommitError,
    SpreadsheetWorkspaceMaterializationError,
    SpreadsheetWorkspaceMaterializationNotFoundError,
    SpreadsheetWorkspaceStaleError,
    materialize_spreadsheet_to_datatable,
)
from backend.models.assets.edges import EMITTER_KIND_SYSTEM, EmitterEnvelope
from backend.models.assets.provenance_operations import ORIGIN_DETERMINISTIC_SYSTEM
from backend.models.tables.data_tables import DataTable
from backend.models.tables.spreadsheets import (
    SpreadsheetWorkspace,
    SpreadsheetWorkspaceMaterialize,
    SpreadsheetWorkspaceRead,
)
from backend.modules.assets import AssetKind
from backend.modules.project_branches.copy_on_write import ensure_working_copy
from backend.modules.provenance.mutation_gateway import record_asset_state_write

logger = logging.getLogger(__name__)
router = APIRouter()

# ---------------------------------------------------------------------------
# Reseed from bound DataTable
# ---------------------------------------------------------------------------


@router.post(
    "/{workspace_id}/reseed",
    response_model=SpreadsheetWorkspaceRead,
)
def reseed_spreadsheet_workspace(
    workspace_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> SpreadsheetWorkspaceRead:
    """Re-run the bound-DataTable seed and overwrite ``state_json``.

    Use cases:

    1. The original create-time seed silently fell through to
       header-only because the source blob was briefly unreachable
       (pre-fix that path was logged-and-swallowed; post-fix it 502s,
       but already-broken workspaces stay broken until reseeded).
    2. The source DataTable gained or lost rows since the workspace
       was created and the operator wants the workbook synced. A table
       with a newer version than the workbook (a newer upload, a
       restore) refuses materialize with 409 until the workbook is
       reseeded; reseeding records that version as the one the
       workbook now holds.

    Destructive on user edits — overwrites whatever is in
    ``state_json`` today. Frontend warns before calling. Returns 502
    when the seed itself fails (object storage / parquet IO), so
    the user sees a real error instead of a header-only "success".
    """
    with get_session() as s:
        # Once a branch has forked this workspace the branch copy owns a new
        # id, so a raw get would report the operator's own copy missing.
        ws = visible_scoped_row_or_none(s, SpreadsheetWorkspace, workspace_id)
        if ws is None:
            raise HTTPException(
                status_code=404,
                detail="Spreadsheet workspace not found",
            )
        verify_asset_capability(
            s,
            project_id=ws.project_id,
            asset_kind=AssetKind.SPREADSHEET_WORKSPACE,
            asset_id=ws.id,
            user=user,
            required_capability="asset.write.content",
            detail="Spreadsheet workspace not found",
        )
        verify_project_export_controls(
            s,
            ws.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )

        if ws.data_source_kind != "datatable" or ws.data_source_id is None:
            raise HTTPException(
                status_code=422,
                detail=(
                    "Spreadsheet must be bound to a DataTable "
                    "(data_source_kind='datatable') to reseed."
                ),
            )
        dt = visible_scoped_row_or_none(s, DataTable, ws.data_source_id)
        if dt is None or dt.project_id != ws.project_id:
            raise HTTPException(
                status_code=404,
                detail="Bound DataTable not found",
            )

        from backend.core.tables.duckdb import BlobUnavailableError

        # Read before seeding: the seed reads the rows of this transaction.
        seeded_transaction_id = dt.live_transaction_id
        try:
            new_state = _seed_state_from_datatable(s, dt)
            _assert_state_json_size(new_state)
        except BlobUnavailableError as exc:
            logger.exception(
                "Reseed failed for spreadsheet %s from datatable %s: %s",
                workspace_id,
                dt.id,
                exc,
            )
            raise HTTPException(
                status_code=502,
                detail=(
                    f"Couldn't read source DataTable '{dt.display_name}': "
                    f"{exc}. Existing workbook state is unchanged — try again."
                ),
            ) from exc

        # The seed succeeded, so the overwrite is about to happen. Reseeding a
        # Main-owned workbook from inside a branch reached the flush guard and
        # failed as "cannot mutate a Main resource from this branch"; fork here
        # rather than above so a failed seed leaves no orphan copy behind.
        ws = ensure_working_copy(
            s,
            ws,
            resource_kind=AssetKind.SPREADSHEET_WORKSPACE.value,
            display_name=ws.name,
            actor_id=parse_actor(user),
        )
        record_asset_state_write(
            s,
            target_kind=AssetKind.SPREADSHEET_WORKSPACE,
            target_id=ws.id,
            project_id=ws.project_id,
            tenant_id=ws.tenant_id,
            actor_id=parse_actor(user),
            operation_type="datatable_resync",
            tool_name="spreadsheet_workspace.sync",
            emitter=EmitterEnvelope(
                emitter_kind=EMITTER_KIND_SYSTEM,
                user_id=parse_actor(user),
                tool_name="spreadsheet_workspace.sync",
            ),
            unit_key="asset:whole",
            locator={},
            origin_class=ORIGIN_DETERMINISTIC_SYSTEM,
        )
        ws.state_json = new_state
        ws.seeded_transaction_id = seeded_transaction_id
        _reset_realtime_workbook(
            s,
            ws.id,
            new_state,
            actor_id=parse_actor(user),
        )
        s.add(ws)
        s.commit()
        s.refresh(ws)
        logger.info(
            "Reseeded spreadsheet %s from datatable %s",
            workspace_id,
            dt.id,
        )
        return _read_spreadsheet_workspace(ws)


# ---------------------------------------------------------------------------
# Materialize back to DataTable
# ---------------------------------------------------------------------------


class SpreadsheetMaterializeResult(OpenResponse):
    """The DataTable transaction a workbook was committed to."""

    datatable_id: uuid.UUID
    transaction_id: uuid.UUID | None
    row_count: int
    columns: list[dict[str, Any]] = Field(description="Committed column schema entries.")
    mode: str
    key_columns: list[str] | None


@router.post(
    "/{workspace_id}/materialize",
    status_code=status.HTTP_200_OK,
    response_model=SpreadsheetMaterializeResult,
)
def materialize_spreadsheet_workspace(
    workspace_id: uuid.UUID,
    body: SpreadsheetWorkspaceMaterialize | None = None,
    user: AuthUser = Depends(get_current_user),
) -> dict[str, Any]:
    """Walk the workbook state, build a DataFrame, and write it
    back to the bound DataTable as a new transaction.

    Reuses ``create_table_from_dataframe`` with ``target_datatable_id``
    so the existing DataTable row gets a new transaction (rather
    than a new row): the registry-driven version-control loop
    (commit ledger, time-travel reads, drift detection) just
    works against this surface as it does for any other write
    path. The legacy connector / manual upload paths land
    transactions the same way.

    Rejection cases:
    - data_source_kind != "datatable" -> 422 (blank and document-
      backed workspaces have nowhere to materialize TO).
    - data_source_id pointing at a missing or cross-project
      DataTable → 404 (defense-in-depth; the create endpoint
      already enforces project match, but ID rebinding via a
      direct PATCH to data_source_id isn't currently exposed
      so this is precautionary).
    - Workbook with too many data rows -> 422.
    - Workbook with no header row / empty cellData -> 422.
    - Bound DataTable has a newer version than the workbook was seeded
      from or last committed as (a newer upload, a restore, another
      writer) -> 409. Committing would replace those rows with the
      workbook's older copy; reseed the workbook from the table first.
    """
    with get_session() as s:
        # Once a branch has forked this workspace the branch copy owns a new
        # id, so a raw get would read Main's workbook instead of the branch's.
        ws = visible_scoped_row_or_none(s, SpreadsheetWorkspace, workspace_id)
        if ws is None:
            raise HTTPException(
                status_code=404,
                detail="Spreadsheet workspace not found",
            )
        verify_asset_capability(
            s,
            project_id=ws.project_id,
            asset_kind=AssetKind.SPREADSHEET_WORKSPACE,
            asset_id=ws.id,
            user=user,
            required_capability="asset.write.content",
            detail="Spreadsheet workspace not found",
        )
        verify_project_irb_active(
            s,
            ws.project_id,
            operation=ProjectPolicyOperation.WORKSPACE_SYNC,
        )
        verify_project_export_controls(
            s,
            ws.project_id,
            user,
            operation=ProjectPolicyOperation.WORKSPACE_SYNC,
        )
        custom = ws.state_json.get("custom")
        lodge_custom = custom.get("lodge") if isinstance(custom, dict) else None
        lodge_custom = lodge_custom if isinstance(lodge_custom, dict) else {}
        if lodge_custom.get("view_mode") == "server_backed":
            raise HTTPException(
                status_code=422,
                detail=(
                    "Large source-backed DataTable views are read-only. "
                    "Edit the DataTable through its governed data workflow."
                ),
            )
        visible_state = None
        if body is not None and body.state_json is not None:
            try:
                visible_state = normalize_workbook_bounds(
                    body.state_json,
                    enforce_excel_limits=True,
                    workbook_name=ws.name,
                )
            except SpreadsheetWorkbookBoundsError as exc:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail=str(exc),
                ) from exc
            _assert_state_json_size(visible_state)
        try:
            result = materialize_spreadsheet_to_datatable(
                s,
                workspace_id=workspace_id,
                actor_id=parse_actor(user),
                state_json=visible_state,
            )
            s.commit()
        except SpreadsheetWorkspaceMaterializationNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except SpreadsheetWorkspaceStaleError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except SpreadsheetWorkspaceMaterializationError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except SpreadsheetWorkspaceCommitError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc

        return {
            "datatable_id": str(result.datatable_id),
            "transaction_id": str(result.transaction_id) if result.transaction_id else None,
            "row_count": result.row_count,
            "columns": result.columns,
            "mode": result.mode,
            "key_columns": result.key_columns,
        }
