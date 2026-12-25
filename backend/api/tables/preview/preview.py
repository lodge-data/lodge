"""Live preview route for DataTables."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import Field

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    verify_project_access,
    verify_project_export_controls,
)
from backend.api.response_docs import OpenResponse, documented
from backend.api.tables.preview.helpers import (
    _contribution_rows_for_locator,
    _focused_window,
    _governed_contribution_rows_for_locator,
    _located_rows_for_locator,
    _parse_preview_locator,
    _preview_row,
    _row_key,
    _rows_for_locator,
    _visible_columns_for_rows,
)
from backend.core.auth.base import AuthUser
from backend.core.tables.access.governor import ReadGovernor
from backend.core.tables.ingestion.branching import visible_table_or_none

router = APIRouter()


class TablePreview(OpenResponse):
    """One page of rows read from the table's live or requested transaction."""

    table: str
    columns: list[str]
    rows: list[dict[str, Any]] = Field(description="Cell values keyed by column name.")
    total_rows: int
    offset: int
    has_more: bool
    source: str = Field(description="Which storage tier served the read.")
    transaction_id: uuid.UUID | None


@router.get("/{table_id}/preview", response_model=documented(TablePreview))
def preview_table(
    table_id: uuid.UUID,
    project_id: uuid.UUID | None = Query(default=None),
    # 1000-row pages let the spreadsheet workspace hydrate a server-backed
    # table into Univer with a handful of requests. The tiered read skips
    # parquet files that end before the offset but fully decodes the file
    # containing the window, so callers paging a whole table should keep
    # the page count small (the workspace bounds itself to 50 pages).
    limit: int = Query(default=20, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
    branch: uuid.UUID | None = Query(default=None),
    as_of_transaction: uuid.UUID | None = Query(default=None),
    locator: str | None = Query(
        default=None,
        description="Optional JSON datatable locator used to return focused preview rows.",
    ),
    user: AuthUser = Depends(get_current_user),
) -> dict:
    """Preview rows from a data table."""
    from backend.core.tables.branches.resolver import (
        BranchResolveError,
        resolve_read_transaction,
    )
    from backend.core.tables.storage.tiered_read import (
        TieredReadError,
        read_rows,
    )

    with get_session() as session:
        dt = visible_table_or_none(session, table_id)
        if dt is None or (project_id is not None and dt.project_id != project_id):
            raise HTTPException(status_code=404, detail="Table not found")
        if dt.archived_at is not None:
            raise HTTPException(status_code=404, detail="Table not found")
        verify_project_access(session, dt.project_id, user, capability="asset.read.content")
        verify_project_export_controls(
            session,
            dt.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
        )

        try:
            txn_id = resolve_read_transaction(
                session,
                datatable_id=dt.id,
                branch_id=branch,
                transaction_id=as_of_transaction,
            )
        except BranchResolveError as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=str(exc),
            ) from exc

        parsed_locator = _parse_preview_locator(locator)
        focused_offset, focused_limit = _focused_window(limit, parsed_locator)
        try:
            result = read_rows(
                session,
                dt,
                limit=focused_limit,
                offset=offset if parsed_locator is None else focused_offset,
                transaction_id=txn_id,
                include_internal_columns=parsed_locator is not None,
            )
        except TieredReadError as exc:
            raise HTTPException(
                status_code=status.HTTP_410_GONE,
                detail=str(exc),
            ) from exc

        served_txn_id = txn_id or (
            dt.live_transaction_id if result.source == "transaction" else None
        )
        focused_rows = _rows_for_locator(result.rows, parsed_locator, offset=focused_offset)
        if not focused_rows and parsed_locator is not None and _row_key(parsed_locator):
            focused_rows = (
                _contribution_rows_for_locator(session, dt, parsed_locator)
                if ReadGovernor.for_table(session, dt).unrestricted
                else _governed_contribution_rows_for_locator(
                    session, dt, parsed_locator, result.rows
                )
            )
            if not focused_rows and len(result.rows) == focused_limit:
                # The first window missed and the table goes on past it. Locate
                # the row in the whole table so a cited row past row 500 opens.
                try:
                    focused_rows = _located_rows_for_locator(
                        session, dt, parsed_locator, transaction_id=txn_id
                    )
                except TieredReadError as exc:
                    raise HTTPException(
                        status_code=status.HTTP_410_GONE,
                        detail=str(exc),
                    ) from exc
        visible_columns = _visible_columns_for_rows(result.columns, focused_rows)
        visible_rows = [_preview_row(row, parsed_locator) for row in focused_rows]
        return {
            "table": dt.display_name,
            "columns": visible_columns,
            "rows": visible_rows,
            "total_rows": dt.row_count,
            "offset": offset if parsed_locator is None else focused_offset,
            "has_more": (parsed_locator is None and offset + len(visible_rows) < dt.row_count),
            "source": result.source,
            "transaction_id": str(served_txn_id) if served_txn_id else None,
        }


__all__ = ["preview_table", "router"]
