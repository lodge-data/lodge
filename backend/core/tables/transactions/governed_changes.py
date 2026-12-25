"""Row changes between two table versions, limited to rows the reader may see."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from typing import Any

from sqlmodel import Session

from backend.core.tables.access.governor import ReadGovernor
from backend.core.tables.access.scope import ACCESS_TUPLE_COLUMN
from backend.core.tables.transactions.change_rows import RowChangeBatch
from backend.core.tables.transactions.changes import (
    ExactChanges,
    FullSnapshotRequired,
    open_transaction_changes,
)
from backend.models.tables.data_tables import DataTable


class GovernedChanges:
    """The ordered change events of an exact plan, masked for one reader."""

    def __init__(self, plan: ExactChanges, governor: ReadGovernor) -> None:
        self._plan = plan
        self._governor = governor

    @property
    def pure_append(self) -> bool:
        return self._plan.pure_append

    def iter_batches(self) -> Iterator[RowChangeBatch]:
        for batch in self._plan.iter_batches():
            rows: list[dict[str, Any]] = []
            locators = []
            for row, locator in zip(batch.rows, batch.locators, strict=True):
                if self._governor.scope.sees_tuple(row.get(ACCESS_TUPLE_COLUMN)):
                    rows.extend(self._governor.apply_rows([row]))
                    locators.append(locator)
            yield replace(batch, rows=rows, locators=locators)


@contextmanager
def open_governed_changes(
    session: Session,
    *,
    datatable: DataTable,
    from_transaction_id: Any,
    to_transaction_id: Any,
) -> Iterator[GovernedChanges | FullSnapshotRequired]:
    governor = ReadGovernor.for_table(session, datatable)
    with open_transaction_changes(
        session,
        datatable=datatable,
        from_transaction_id=from_transaction_id,
        to_transaction_id=to_transaction_id,
    ) as plan:
        yield GovernedChanges(plan, governor) if isinstance(plan, ExactChanges) else plan
