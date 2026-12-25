"""Rows a live pipeline step has not processed yet, read from table history.

A live table keeps getting rows, so a step that runs every window must read
only what arrived since it last ran. Each consumer (an ontology mapping, an
incremental transform) keeps a cursor per input table: the last table
transaction it processed. ``new_rows`` returns the rows committed after that
transaction; the caller advances the cursor with ``advance`` in the same
database transaction as its own writes.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from typing import Any

from sqlmodel import Session, col, select

from backend.core.tables.storage.tiered_read import read_rows
from backend.core.tables.transactions.governed_changes import (
    GovernedChanges,
    open_governed_changes,
)
from backend.models.base import utcnow
from backend.models.tables.data_tables import DataTable
from backend.models.tables.read_cursors import CONSUMER_KINDS, DataTableReadCursor

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class NewRows:
    rows: list[dict[str, Any]]
    # The table head these rows run up to; advance the cursor to it on success.
    head_transaction_id: uuid.UUID | None
    # Where the consumer's cursor stood: the rows came after this transaction.
    after_transaction_id: uuid.UUID | None = None
    # True when history could not be read exactly and the whole table was read.
    full_read: bool = False


def cursor_for(
    session: Session, *, consumer_kind: str, consumer_id: uuid.UUID, datatable_id: uuid.UUID
) -> DataTableReadCursor | None:
    return session.exec(
        select(DataTableReadCursor)
        .where(col(DataTableReadCursor.consumer_kind) == consumer_kind)
        .where(col(DataTableReadCursor.consumer_id) == consumer_id)
        .where(col(DataTableReadCursor.datatable_id) == datatable_id)
    ).first()


def new_rows(
    session: Session, *, datatable: DataTable, consumer_kind: str, consumer_id: uuid.UUID
) -> NewRows:
    """Rows inserted into ``datatable`` after the consumer's cursor, oldest first."""

    head = datatable.live_transaction_id
    cursor = cursor_for(
        session, consumer_kind=consumer_kind, consumer_id=consumer_id, datatable_id=datatable.id
    )
    after = cursor.transaction_id if cursor is not None else None
    if head is None or head == after:
        return NewRows(rows=[], head_transaction_id=head, after_transaction_id=after)
    if after is None:
        return NewRows(rows=list(read_rows(session, datatable).rows), head_transaction_id=head)
    with open_governed_changes(
        session, datatable=datatable, from_transaction_id=after, to_transaction_id=head
    ) as plan:
        if isinstance(plan, GovernedChanges):
            rows: list[dict[str, Any]] = []
            for batch in plan.iter_batches():
                if batch.operation == "insert":
                    rows.extend(batch.rows)
            return NewRows(rows=rows, head_transaction_id=head, after_transaction_id=after)
        logger.warning(
            "table %s history after %s is not exactly readable (%s); reading every row",
            datatable.id,
            after,
            plan.reason,
        )
    return NewRows(
        rows=list(read_rows(session, datatable).rows),
        head_transaction_id=head,
        after_transaction_id=after,
        full_read=True,
    )


def advance(
    session: Session,
    *,
    datatable: DataTable,
    consumer_kind: str,
    consumer_id: uuid.UUID,
    transaction_id: uuid.UUID | None,
) -> None:
    """Record that the consumer has processed ``datatable`` through ``transaction_id``."""

    if consumer_kind not in CONSUMER_KINDS:
        raise ValueError(f"unknown table cursor consumer {consumer_kind!r}")
    cursor = cursor_for(
        session, consumer_kind=consumer_kind, consumer_id=consumer_id, datatable_id=datatable.id
    )
    if cursor is None:
        cursor = DataTableReadCursor(
            tenant_id=datatable.tenant_id,
            project_id=datatable.project_id,
            consumer_kind=consumer_kind,
            consumer_id=consumer_id,
            datatable_id=datatable.id,
        )
    cursor.transaction_id = transaction_id
    cursor.updated_at = utcnow()
    session.add(cursor)


__all__ = ["NewRows", "advance", "cursor_for", "new_rows"]
