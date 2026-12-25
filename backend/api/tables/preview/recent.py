"""The newest rows of a table that keeps getting rows.

Stored row order is not arrival order: a read walks data files in manifest
order, and compaction rewrites them. Arrival order lives in table history, so
the newest rows are read from the inserts of the latest append transactions.
"""

from __future__ import annotations

import uuid
from collections import deque
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import Field
from sqlmodel import Session, col, select

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    verify_project_access,
    verify_project_export_controls,
)
from backend.api.response_docs import OpenResponse, documented
from backend.core.auth.base import AuthUser
from backend.core.tables.access.governor import ReadGovernor
from backend.core.tables.ingestion.branching import visible_table_or_none
from backend.core.tables.ingestion.core import is_internal_column
from backend.core.tables.storage.tiered_read import TieredReadError, read_rows
from backend.core.tables.transactions.governed_changes import (
    GovernedChanges,
    open_governed_changes,
)
from backend.models.tables.data_tables import DataTable
from backend.models.tables.transactions import DataTableTransaction

router = APIRouter()

#: How many transactions back the newest rows are looked for.
RECENT_TRANSACTION_SCAN = 200


class RecentRows(OpenResponse):
    """The newest rows of a table, newest first."""

    columns: list[str]
    rows: list[dict[str, Any]] = Field(description="Cell values keyed by column name.")
    total_rows: int | None
    arrival_order: bool = Field(
        description=(
            "True when the rows are in the order they arrived. False when the table's "
            "history cannot show that, and the rows are in stored order."
        )
    )


def _range_start(history: list[tuple[uuid.UUID, str, int]], limit: int) -> uuid.UUID | None:
    """The transaction the newest ``limit`` rows were appended after, newest-first
    ``history``; None when history does not reach back that far."""

    covered = 0
    for index, (transaction_id, transaction_type, row_count) in enumerate(history):
        if transaction_type != "append":
            return transaction_id
        covered += row_count
        if covered >= limit:
            following = index + 1
            return history[following][0] if following < len(history) else None
    return None


def _visible(row: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in row.items() if not is_internal_column(str(key))}


def recent_rows(session: Session, table: DataTable, limit: int) -> tuple[list[dict], bool]:
    """Up to ``limit`` newest rows, newest first, and whether that order is exact."""

    head = table.live_transaction_id
    if head is None:
        return [], True
    history = [
        (row[0], row[1], int(row[2] or 0))
        for row in session.exec(
            select(
                col(DataTableTransaction.id),
                col(DataTableTransaction.transaction_type),
                col(DataTableTransaction.row_count),
            )
            .where(col(DataTableTransaction.datatable_id) == table.id)
            .order_by(
                col(DataTableTransaction.committed_at).desc(),
                col(DataTableTransaction.created_at).desc(),
            )
            .limit(RECENT_TRANSACTION_SCAN)
        ).all()
    ]
    # History is newest first; the live head must lead it or the walk means nothing.
    start = _range_start(history, limit) if history and history[0][0] == head else None
    if start is None:
        return [_visible(row) for row in read_rows(session, table, limit=limit).rows], False
    appended: deque[dict[str, Any]] = deque(maxlen=limit)
    if start != head:
        with open_governed_changes(
            session, datatable=table, from_transaction_id=start, to_transaction_id=head
        ) as plan:
            if not isinstance(plan, GovernedChanges):
                rows = read_rows(session, table, limit=limit).rows
                return [_visible(row) for row in rows], False
            for batch in plan.iter_batches():
                if batch.operation == "insert":
                    appended.extend(batch.rows)
    newest = [_visible(row) for row in reversed(appended)]
    if len(newest) == limit:
        return newest, True
    # Every row stored at ``start`` arrived before the appends after it. A snapshot's
    # rows arrived together; any other write keeps older history in unknown order.
    older = read_rows(session, table, limit=limit - len(newest), transaction_id=start).rows
    newest.extend(_visible(row) for row in older)
    start_type = next(kind for transaction_id, kind, _ in history if transaction_id == start)
    return newest, start_type == "snapshot"


@router.get("/{table_id}/recent-rows", response_model=documented(RecentRows))
def read_recent_rows(
    table_id: uuid.UUID,
    limit: int = Query(default=50, ge=1, le=500),
    user: AuthUser = Depends(get_current_user),
) -> dict:
    """The newest rows of a table, newest first: what a live preview shows."""

    with get_session() as session:
        table = visible_table_or_none(session, table_id)
        if table is None or table.archived_at is not None:
            raise HTTPException(status_code=404, detail="Table not found")
        verify_project_access(session, table.project_id, user, capability="asset.read.content")
        verify_project_export_controls(
            session,
            table.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
        )
        try:
            rows, arrival_order = recent_rows(session, table, limit)
        except TieredReadError as exc:
            raise HTTPException(status_code=410, detail=str(exc)) from exc
        governor = ReadGovernor.for_table(session, table)
        columns = governor.visible_columns([
            str(column["name"])
            for column in table.columns or []
            if isinstance(column, dict)
            and column.get("name")
            and not is_internal_column(str(column["name"]))
        ])
        return RecentRows(
            columns=columns,
            rows=rows,
            total_rows=table.row_count if governor.unrestricted else None,
            arrival_order=arrival_order,
        ).model_dump()


__all__ = ["RecentRows", "read_recent_rows", "recent_rows", "router"]
