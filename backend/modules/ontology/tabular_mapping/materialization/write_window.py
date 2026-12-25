"""Size each committed row window by what it costs, not by a fixed row count.

A row window is one work transaction: the rows' projection, then the drain
that writes their outputs, then the fenced phase commit. Until that commit the
transaction holds the row locks of every relationship and entity it touched
and the project's access fence, which access applies and table reads wait on.

A fixed 10,000-row window made that duration depend on the mapping instead of
the database. A mapping with many outputs per source row (edges, contributions,
evidence, provenance) can spend many minutes per window draining 10,000 rows,
with one transaction open the whole time.

Every window boundary is already an arbitrary row boundary (the resume cursor,
scratch ledgers, and cross-window caches are built for any window size), so the
size is free to change between windows. The next window is sized from the one
that just committed: at most ``WINDOW_TARGET_SECONDS`` of measured wall time
and ``WINDOW_ITEM_BUDGET`` buffered outputs, growing at most fourfold per
window so a fast window cannot overshoot into a slow one. The first window is
small because nothing has been measured yet.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from time import perf_counter
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from backend.modules.ontology.tabular_mapping.materialization.state import MaterializedRows

WINDOW_TARGET_SECONDS = 30.0
WINDOW_ITEM_BUDGET = 20_000
FIRST_WINDOW_ROWS = 1_000
_MAX_GROWTH = 4


@dataclass
class WriteWindow:
    """Adaptive row count for the next committed window, capped at ``max_rows``."""

    max_rows: int
    rows: int = field(init=False)
    _opened_at: float = field(init=False)

    def __post_init__(self) -> None:
        if self.max_rows < 1:
            raise ValueError("a write window needs at least one row")
        self.rows = min(FIRST_WINDOW_ROWS, self.max_rows)
        self._opened_at = perf_counter()

    def open(self) -> int:
        """Start timing a new window (its transaction began at the last commit)."""

        self._opened_at = perf_counter()
        return self.rows

    def drain(
        self,
        drain: Callable[[MaterializedRows], None],
        result: MaterializedRows,
        *,
        rows: int,
    ) -> None:
        """Commit this window's ``rows`` through ``drain`` and size the next window."""

        items = result.pending_write_item_count()
        drain(result)
        self.committed(rows=rows, items=items)

    def committed(self, *, rows: int, items: int) -> None:
        """Size the next window from the ``rows`` and ``items`` that just committed."""

        if rows < 1:
            return
        seconds = perf_counter() - self._opened_at
        limit = rows * _MAX_GROWTH
        if seconds > 0:
            limit = min(limit, int(rows * WINDOW_TARGET_SECONDS / seconds))
        if items > 0:
            limit = min(limit, rows * WINDOW_ITEM_BUDGET // items)
        self.rows = max(1, min(self.max_rows, limit))


def persisting_window(
    write_batch_size: int | None, drain: Callable[[MaterializedRows], None] | None
) -> WriteWindow | None:
    """The adaptive window of a caller that commits per window, else ``None``."""

    if drain is None or write_batch_size is None:
        return None
    return WriteWindow(max_rows=write_batch_size)


__all__ = [
    "FIRST_WINDOW_ROWS",
    "WINDOW_ITEM_BUDGET",
    "WINDOW_TARGET_SECONDS",
    "WriteWindow",
    "persisting_window",
]
