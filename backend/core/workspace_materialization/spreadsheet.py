"""Spreadsheet workspace materialization.

This module is the registry-backed twin of the legacy
``POST /spreadsheet-workspaces/{id}/materialize`` route. The route remains
for existing callers, but new surfaces should go through the workspace
materialization dispatcher so manual UI, agents, and pipeline nodes share
one contract.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Optional

if TYPE_CHECKING:
    import pandas as pd

from sqlmodel import Session

from backend.core.registry.modules import (
    WorkspaceMaterializationRequest,
    WorkspaceMaterializationResult,
)
from backend.core.spreadsheets.workbook import normalize_workbook_bounds
from backend.models.tables.spreadsheets import SpreadsheetWorkspace
from backend.modules.asset_graph.core.downstream_policy import (
    DOWNSTREAM_POLICIES,
    DOWNSTREAM_POLICY_IMMEDIATE,
)
from backend.modules.assets import AssetKind

logger = logging.getLogger(__name__)

# Mirrors the seed cap in backend.api.spreadsheet_workspace. A spreadsheet
# workspace is an interactive editing surface; full-scale reshaping belongs
# in transforms/connectors where execution is already chunked and observable.
MATERIALIZE_ROW_CAP = 10_000


@dataclass(frozen=True)
class SpreadsheetWorkspaceCommitResult:
    """Operator-visible result of committing a spreadsheet workspace."""

    datatable_id: uuid.UUID
    transaction_id: uuid.UUID | None
    row_count: int
    columns: list[dict[str, Any]]
    mode: str
    key_columns: list[str] | None


class SpreadsheetWorkspaceMaterializationError(ValueError):
    """Raised for user-correctable spreadsheet materialization failures."""


class SpreadsheetWorkspaceMaterializationNotFoundError(SpreadsheetWorkspaceMaterializationError):
    """Raised when the workspace or bound primitive target is missing."""


class SpreadsheetWorkspaceStaleError(SpreadsheetWorkspaceMaterializationError):
    """The bound DataTable has a newer version than the workbook was seeded from.

    Materialize writes the whole sheet back to the table, so committing would
    silently replace the newer rows (an upload, a restore, another writer)
    with the sheet's older copy. The caller syncs the sheet from the table
    and commits again. API surfaces map this to 409.
    """


STALE_WORKBOOK_DETAIL = (
    "The table has a newer version than this spreadsheet. "
    "Sync the spreadsheet from the table first."
)


class SpreadsheetWorkspaceCommitError(RuntimeError):
    """Raised when the DataTable transaction write fails internally."""


class WorkbookTooLargeError(SpreadsheetWorkspaceMaterializationError):
    """Raised when workbook data rows exceed ``MATERIALIZE_ROW_CAP``."""

    def __init__(self, row_count: int) -> None:
        super().__init__(f"workbook has {row_count} data rows")
        self.row_count = row_count


def user_visible_columns(columns: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """Filter Lodge-internal columns out of DataTable column metadata."""

    from backend.core.tables.ingestion.core import is_internal_column

    return [
        c
        for c in (columns or [])
        if isinstance(c, dict) and not is_internal_column(c.get("name", ""))
    ]


def workbook_to_dataframe(state_json: dict[str, Any]) -> "pd.DataFrame":
    """Walk a Univer workbook blob and return the first sheet as a DataFrame."""

    import pandas as pd

    sheets = state_json.get("sheets") or {}
    if not isinstance(sheets, dict) or not sheets:
        return pd.DataFrame()

    order = state_json.get("sheetOrder") or list(sheets.keys())
    sheet = sheets.get(order[0]) if order else None
    if not isinstance(sheet, dict):
        return pd.DataFrame()
    cell_data = sheet.get("cellData") or {}
    if not isinstance(cell_data, dict):
        return pd.DataFrame()

    def _to_int(key: object) -> int:
        try:
            return int(str(key))
        except (TypeError, ValueError):
            return -1

    sorted_row_keys = sorted(cell_data.keys(), key=_to_int)
    if not sorted_row_keys:
        return pd.DataFrame()

    header_row = cell_data.get(sorted_row_keys[0]) or {}
    if not isinstance(header_row, dict) or not header_row:
        return pd.DataFrame()
    sorted_col_keys = sorted(header_row.keys(), key=_to_int)
    column_names = [
        str(((header_row.get(col_key) or {}).get("v") or "")).strip() or f"column_{idx}"
        for idx, col_key in enumerate(sorted_col_keys)
    ]

    data_row_keys = sorted_row_keys[1:]
    if len(data_row_keys) > MATERIALIZE_ROW_CAP:
        raise WorkbookTooLargeError(len(data_row_keys))

    rows: list[list[Any]] = []
    for row_key in data_row_keys:
        row_cells = cell_data.get(row_key) or {}
        if not isinstance(row_cells, dict):
            continue
        rows.append([((row_cells.get(col_key) or {}).get("v")) for col_key in sorted_col_keys])

    return pd.DataFrame(rows, columns=column_names)


def _downstream_policy(options: Mapping[str, Any] | None) -> str:
    raw = (options or {}).get("downstream_policy")
    if raw is None:
        return DOWNSTREAM_POLICY_IMMEDIATE
    policy = str(raw)
    if policy not in DOWNSTREAM_POLICIES:
        raise SpreadsheetWorkspaceMaterializationError(
            f"downstream_policy must be one of: {sorted(DOWNSTREAM_POLICIES)}"
        )
    return policy


def materialize_spreadsheet_to_datatable(
    session: Session,
    *,
    workspace_id: uuid.UUID,
    actor_id: Optional[uuid.UUID],
    options: Mapping[str, Any] | None = None,
    state_json: Mapping[str, Any] | None = None,
) -> SpreadsheetWorkspaceCommitResult:
    """Commit a DataTable-bound spreadsheet workspace as a new transaction."""

    from backend.core.ontology.branch_scope import visible_scoped_row_or_none
    from backend.core.security.sql_safety import PG_IDENT_RE
    from backend.core.tables.ingestion.branching import visible_table_or_none
    from backend.core.tables.ingestion.core import (
        build_schema_snapshot,
        create_table_from_dataframe,
        sanitize_and_deduplicate_columns,
    )
    from backend.core.tables.transactions import (
        TransactionCommitError,
        commit_upsert,
    )

    # Once a branch has forked this workspace the branch copy owns a new id;
    # its state and seed, not Main's, are what this branch commits.
    workspace = visible_scoped_row_or_none(session, SpreadsheetWorkspace, workspace_id)
    if workspace is None:
        raise SpreadsheetWorkspaceMaterializationNotFoundError("Spreadsheet workspace not found")

    if workspace.data_source_kind != "datatable" or workspace.data_source_id is None:
        raise SpreadsheetWorkspaceMaterializationError(
            "Spreadsheet must be bound to a DataTable "
            "(data_source_kind='datatable') before materialize."
        )

    # Resolve through the branch overlay: once this branch has materialized
    # once, the bound id is Main's and the row that must be read is the
    # branch's working copy.
    datatable = visible_table_or_none(session, workspace.data_source_id)
    if datatable is None or datatable.project_id != workspace.project_id:
        raise SpreadsheetWorkspaceMaterializationNotFoundError(
            "Bound DataTable not found in this project."
        )
    if datatable.archived_at is not None:
        raise SpreadsheetWorkspaceMaterializationError(
            "Bound DataTable is archived; unarchive before materializing the spreadsheet."
        )

    try:
        dataframe = workbook_to_dataframe(
            normalize_workbook_bounds(
                dict(state_json) if state_json is not None else workspace.state_json or {},
                workbook_name=workspace.name,
            )
        )
    except WorkbookTooLargeError as exc:
        raise SpreadsheetWorkspaceMaterializationError(
            f"Workbook has {exc.row_count} data rows; materialize "
            f"cap is {MATERIALIZE_ROW_CAP}. Edit a smaller slice "
            "or go through a transform / connector path for the full dataset."
        ) from exc

    if len(dataframe.columns) == 0:
        raise SpreadsheetWorkspaceMaterializationError(
            "Workbook has no data rows; nothing to materialize. "
            "Add a header row and at least one data row first."
        )

    dataframe.columns = sanitize_and_deduplicate_columns(dataframe.columns.tolist())
    downstream_policy = _downstream_policy(options)
    materialization_context: dict[str, Any] = {
        "producer_kind": "workspace",
        "producer_id": str(workspace.id),
        "project_id": str(workspace.project_id),
    }
    if actor_id is not None:
        materialization_context["trigger_actor_id"] = str(actor_id)

    if datatable.pk_columns:
        for column_name in dataframe.columns:
            if not PG_IDENT_RE.fullmatch(str(column_name)):
                raise SpreadsheetWorkspaceMaterializationError(
                    f"Unsafe column name {column_name!r} after sanitize. Rename and try again."
                )
        schema_snapshot = build_schema_snapshot(dataframe)
        missing_pk = [key for key in datatable.pk_columns if key not in dataframe.columns]
        if missing_pk:
            raise SpreadsheetWorkspaceMaterializationError(
                f"Workbook is missing the bound DataTable's primary key column(s) "
                f"{missing_pk!r} - required for an upsert materialize. "
                "Restore the column header(s) or sync from source first."
            )

        # Checked once the workbook is parsed and valid, so the table's write
        # lock is held only from here through the commit, not during the parse.
        _refuse_stale_workbook(session, workspace, datatable)
        idempotency_key = f"spreadsheet-materialize:{workspace_id}:{datatable.live_transaction_id}"
        try:
            tx_result = commit_upsert(
                session,
                datatable_id=datatable.id,
                df=dataframe,
                schema_snapshot=schema_snapshot,
                key_columns=list(datatable.pk_columns),
                idempotency_key=idempotency_key,
                committed_by=actor_id,
                message=f"materialize from spreadsheet {workspace_id}",
                downstream_policy=downstream_policy,
                materialization_context=materialization_context,
            )
        except TransactionCommitError as exc:
            logger.exception(
                "commit_upsert failed for workspace %s: %s",
                workspace_id,
                exc,
            )
            raise SpreadsheetWorkspaceCommitError("Materialize failed; check server logs.") from exc
        session.flush()
        # commit_upsert copies an inherited table on first write, so the row
        # this materialize actually landed in may not be the one looked up.
        datatable = visible_table_or_none(session, datatable.id) or datatable
        session.refresh(datatable)
        _record_committed_seed(session, workspace, datatable, actor_id=actor_id)
        logger.info(
            "Materialized spreadsheet %s -> datatable %s (upsert, key=%s) tx=%s rows=%d",
            workspace_id,
            datatable.id,
            list(datatable.pk_columns or []),
            tx_result.transaction_id,
            tx_result.row_count,
        )
        return SpreadsheetWorkspaceCommitResult(
            datatable_id=datatable.id,
            transaction_id=tx_result.transaction_id,
            row_count=tx_result.row_count,
            columns=user_visible_columns(datatable.columns),
            mode="upsert",
            key_columns=list(datatable.pk_columns or []),
        )

    _refuse_stale_workbook(session, workspace, datatable)
    updated_datatable = create_table_from_dataframe(
        session=session,
        project_id=workspace.project_id,
        display_name=datatable.display_name,
        df=dataframe,
        source_filename=f"spreadsheet:{workspace_id}",
        target_datatable_id=datatable.id,
        downstream_policy=downstream_policy,
        materialization_context=materialization_context,
    )
    session.refresh(updated_datatable)
    _record_committed_seed(session, workspace, updated_datatable, actor_id=actor_id)
    logger.info(
        "Materialized spreadsheet %s -> datatable %s (snapshot, no pk_columns) tx=%s rows=%d",
        workspace_id,
        updated_datatable.id,
        updated_datatable.live_transaction_id,
        updated_datatable.row_count,
    )
    return SpreadsheetWorkspaceCommitResult(
        datatable_id=updated_datatable.id,
        transaction_id=updated_datatable.live_transaction_id,
        row_count=updated_datatable.row_count,
        columns=user_visible_columns(updated_datatable.columns),
        mode="snapshot",
        key_columns=None,
    )


def _refuse_stale_workbook(
    session: Session,
    workspace: SpreadsheetWorkspace,
    datatable: Any,
) -> None:
    """Refuse a commit when the table moved past the version the sheet holds.

    Takes the table's write lock first, the one every transaction commit to
    this table takes (a replace included), and re-reads the live transaction
    under it:
    a replace that commits between this check and the sheet's own commit
    would otherwise still be overwritten. On a branch that has not written
    the table yet, ``datatable`` is Main's row, so a newer upload on Main is
    seen; once the branch owns a working copy, only the branch's own writes
    move it.
    """

    from backend.core.tables.transactions.common import _acquire_datatable_write_lock

    _acquire_datatable_write_lock(session, datatable.id)
    session.refresh(datatable, attribute_names=["live_transaction_id"])
    if workspace.seeded_transaction_id is None:
        # Created before seeds were recorded and missed by migration 0933's
        # backfill (an older server made it during the deploy). The backfill
        # takes the table's current version as the seed, and so does this.
        return
    if workspace.seeded_transaction_id != datatable.live_transaction_id:
        logger.info(
            "Refused stale materialize of spreadsheet %s: seeded from %s, table %s is at %s",
            workspace.id,
            workspace.seeded_transaction_id,
            datatable.id,
            datatable.live_transaction_id,
        )
        raise SpreadsheetWorkspaceStaleError(STALE_WORKBOOK_DETAIL)


def _record_committed_seed(
    session: Session,
    workspace: SpreadsheetWorkspace,
    datatable: Any,
    *,
    actor_id: Optional[uuid.UUID],
) -> None:
    """The sheet now matches the transaction it just committed.

    Without this the sheet's own commit would read as a newer version and
    refuse the next materialize. A branch commit records it on the branch's
    copy of the workspace, the same copy its other edits write.
    """

    from backend.modules.project_branches.copy_on_write import ensure_working_copy

    workspace = ensure_working_copy(
        session,
        workspace,
        resource_kind=AssetKind.SPREADSHEET_WORKSPACE.value,
        display_name=workspace.name,
        actor_id=actor_id,
    )
    workspace.seeded_transaction_id = datatable.live_transaction_id
    session.add(workspace)
    session.flush()


def materialize_spreadsheet_workspace(
    session: Session,
    request: WorkspaceMaterializationRequest,
) -> WorkspaceMaterializationResult:
    """Materialize a spreadsheet workspace into its bound DataTable."""

    if request.target_asset_kind != AssetKind.DATATABLE:
        raise SpreadsheetWorkspaceMaterializationError(
            "Spreadsheet workspace can only materialize DataTables"
        )
    if request.target_mode != "commit_existing":
        raise SpreadsheetWorkspaceMaterializationError(
            "Spreadsheet workspace materialization supports only commit_existing"
        )
    if request.target_asset_id is not None:
        raise SpreadsheetWorkspaceMaterializationError(
            "Spreadsheet workspace materialization derives the bound DataTable from the workspace"
        )

    try:
        result = materialize_spreadsheet_to_datatable(
            session,
            workspace_id=request.workspace_id,
            actor_id=request.actor_id,
            options=request.options,
        )
    except SpreadsheetWorkspaceMaterializationNotFoundError as exc:
        from backend.core.workspace_materialization import WorkspaceMaterializationNotFoundError

        raise WorkspaceMaterializationNotFoundError(str(exc)) from exc
    except SpreadsheetWorkspaceStaleError as exc:
        from backend.core.workspace_materialization import WorkspaceMaterializationConflictError

        raise WorkspaceMaterializationConflictError(str(exc)) from exc
    return WorkspaceMaterializationResult(
        asset_kind=AssetKind.DATATABLE,
        asset_id=result.datatable_id,
        target_mode=request.target_mode,
        transaction_id=result.transaction_id,
        metadata={
            "row_count": result.row_count,
            "mode": result.mode,
            "key_columns": result.key_columns,
        },
    )


def materializer_factory():
    return materialize_spreadsheet_workspace


__all__ = [
    "MATERIALIZE_ROW_CAP",
    "STALE_WORKBOOK_DETAIL",
    "SpreadsheetWorkspaceCommitError",
    "SpreadsheetWorkspaceCommitResult",
    "SpreadsheetWorkspaceMaterializationError",
    "SpreadsheetWorkspaceMaterializationNotFoundError",
    "SpreadsheetWorkspaceStaleError",
    "WorkbookTooLargeError",
    "materialize_spreadsheet_to_datatable",
    "materialize_spreadsheet_workspace",
    "materializer_factory",
    "user_visible_columns",
    "workbook_to_dataframe",
]
