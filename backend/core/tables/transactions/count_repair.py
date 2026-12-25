"""Repair DataTable row counts left too low by overlapping upsert delete files.

Before the upsert delete scan skipped rows already removed, re-upserting the
same keys wrote delete files that named those rows again. Reads were right
(readers union delete positions), but every count computed as data rows minus
delete rows came out low: ``data_table_stats.record_count`` and each later
transaction's ``effective_row_count``. A model run pinned to such a
transaction is refused at staging because the export does not match.

The true count at a transaction is the live data files' rows minus the
distinct positions their live delete files remove. A table is affected when
that differs from the recorded count at any transaction. History is computed
in one pass over the table's files (``historical_true_counts``), so each
delete blob is read once however many transactions the table has. Repair:

1. Head: compaction rewrites every data file that has deletes and closes all
   delete files, leaving one de-duplicated delete file at most, so the next
   commit's count (and every count after) is right again.
2. History: each transaction whose recorded ``effective_row_count`` differs
   from the true count at it is corrected. Nothing else in the ledger changes.
"""

from __future__ import annotations

import uuid
from collections import defaultdict, deque
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from contextvars import copy_context
from dataclasses import dataclass, field
from datetime import datetime
from functools import partial
from typing import TYPE_CHECKING

from sqlalchemy import text
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.core.tables.duckdb import _load_delete_positions
from backend.core.tables.duckdb.delete_positions import DeletePositionIndex
from backend.core.tables.duckdb.storage import _resolve_active_files
from backend.core.tables.storage.tenant import datatable_storage_scope
from backend.models.tables.data_tables import STORAGE_FORMAT_ICEBERG, DataTable
from backend.models.tables.files import (
    CONTENT_DATA,
    CONTENT_DELETE,
    DataTableFile,
    DataTableStats,
)
from backend.models.tables.transactions import DataTableTransaction

if TYPE_CHECKING:
    import numpy as np


@dataclass
class CountRepair:
    datatable_id: uuid.UUID
    branch_id: uuid.UUID | None
    display_name: str
    head_recorded: int
    head_true: int
    # (transaction id, recorded effective_row_count, true count)
    transactions: list[tuple[uuid.UUID, int | None, int]] = field(default_factory=list)

    @property
    def head_wrong(self) -> bool:
        return self.head_recorded != self.head_true

    def as_dict(self) -> dict:
        return {
            "datatable_id": str(self.datatable_id),
            "project_branch_id": str(self.branch_id) if self.branch_id else None,
            "display_name": self.display_name,
            "head_recorded": self.head_recorded,
            "head_true": self.head_true,
            "transactions_wrong": [
                {"transaction_id": str(t), "recorded": r, "true": c}
                for t, r, c in self.transactions
            ],
        }


def true_row_count(session: Session, dt: DataTable, transaction_id: uuid.UUID | None) -> int:
    """Rows a read returns at ``transaction_id`` (HEAD when None)."""
    files = _resolve_active_files(session, dt, transaction_id)
    data = [f for f in files if f.content == CONTENT_DATA]
    deletes = [f for f in files if f.content == CONTENT_DELETE]
    removed = _load_delete_positions(deletes) if deletes else {}
    return sum(
        max(0, int(f.row_count or 0) - (len(removed[f.id]) if f.id in removed else 0)) for f in data
    )


def historical_true_counts(
    session: Session, dt: DataTable, txs: Sequence[DataTableTransaction]
) -> dict[uuid.UUID, int]:
    """``true_row_count(session, dt, tx.id)`` for every transaction in ``txs``, in one pass.

    Recomputing each transaction from scratch lists every file row and reads
    every live delete blob per transaction, O(transactions x files): a 37,000
    transaction table did not finish in five hours. A file is live at S when its
    begin transaction committed at or before S and its end transaction (if any)
    committed after S, the same rule as ``_resolve_active_files``. So this sweeps
    begin and end events in commit order, applying each file once, and reads the
    count at each transaction's commit time. Transactions that share a commit
    time see the same files, as they do in a time-travel read.
    """
    committed_at = {tx.id: tx.committed_at for tx in txs}
    data_rows = session.execute(
        select(
            DataTableFile.id,
            DataTableFile.row_count,
            DataTableFile.begin_transaction_id,
            DataTableFile.end_transaction_id,
        ).where(DataTableFile.datatable_id == dt.id, DataTableFile.content == CONTENT_DATA)
    ).all()
    delete_files = session.exec(
        select(DataTableFile).where(
            DataTableFile.datatable_id == dt.id, DataTableFile.content == CONTENT_DELETE
        )
    ).all()
    window_ids = {row.begin_transaction_id for row in data_rows}
    window_ids.update(row.end_transaction_id for row in data_rows if row.end_transaction_id)
    window_ids.update(f.begin_transaction_id for f in delete_files)
    window_ids.update(f.end_transaction_id for f in delete_files if f.end_transaction_id)
    missing = window_ids - committed_at.keys()
    if missing:
        committed_at.update(
            {
                identifier: committed
                for identifier, committed in session.execute(
                    select(DataTableTransaction.id, DataTableTransaction.committed_at).where(
                        col(DataTableTransaction.id).in_(missing)
                    )
                ).all()
            }
        )

    sweep = _LiveCountSweep()
    events: list[tuple[datetime, Callable[[], None]]] = []
    for row in data_rows:
        window = _live_window(committed_at, row.begin_transaction_id, row.end_transaction_id)
        if window is not None:
            events.append((window[0], partial(sweep.open_data, row.id, int(row.row_count or 0))))
            if window[1] is not None:
                events.append((window[1], partial(sweep.close_data, row.id)))
    # A delete file that opens after the last transaction is never read.
    last_at = max((tx.committed_at for tx in txs), default=None)
    opened: list[tuple[datetime, DataTableFile]] = []
    for f in delete_files:
        window = _live_window(committed_at, f.begin_transaction_id, f.end_transaction_id)
        if window is not None and last_at is not None and window[0] <= last_at:
            opened.append((window[0], f))
            if window[1] is not None:
                events.append((window[1], partial(sweep.close_delete, f.id)))
    opened.sort(key=lambda item: item[0])
    # Every event at or before S is applied before S is read, and the sweep's
    # state depends only on which files are live, so same-time order is free.
    # Both sorts are stable, so delete files open in ``opened`` order, the
    # order the prefetch fetches them.
    with _DeletePrefetch([f for _, f in opened]) as prefetch:
        for opens_at, f in opened:
            events.append((opens_at, partial(_open_delete, sweep, prefetch, f)))
        events.sort(key=lambda event: event[0])

        counts: dict[uuid.UUID, int] = {}
        next_event = 0
        for tx in sorted(txs, key=lambda t: t.committed_at):
            while next_event < len(events) and events[next_event][0] <= tx.committed_at:
                events[next_event][1]()
                next_event += 1
            counts[tx.id] = sweep.count()
    return counts


def _open_delete(sweep: _LiveCountSweep, prefetch: _DeletePrefetch, f: DataTableFile) -> None:
    sweep.open_delete(f.id, prefetch.positions(f))


class _DeletePrefetch:
    """Delete blobs fetched a bounded number ahead of the sweep, in the order it opens them.

    Each blob is one storage round trip, and a
    table can have thousands; fetching serially made blob latency the whole
    run. At most ``ahead`` decoded files are held beyond the sweep's own state.
    """

    def __init__(self, files: list[DataTableFile], workers: int = 8, ahead: int = 32) -> None:
        self._pending = deque(files)
        self._queued: deque[tuple[uuid.UUID, Future[DeletePositionIndex]]] = deque()
        self._ahead = ahead
        self._executor = ThreadPoolExecutor(
            max_workers=workers, thread_name_prefix="count-repair-deletes"
        )
        self._fill()

    def __enter__(self) -> _DeletePrefetch:
        return self

    def __exit__(self, *exc: object) -> None:
        self._executor.shutdown(wait=True, cancel_futures=True)

    def positions(self, f: DataTableFile) -> DeletePositionIndex:
        queued_id, future = self._queued.popleft()
        if queued_id != f.id:
            raise RuntimeError(f"delete file {f.id} opened out of prefetch order")
        index = future.result()
        self._fill()
        return index

    def _fill(self) -> None:
        while self._pending and len(self._queued) < self._ahead:
            f = self._pending.popleft()
            # Storage and tenant scope are context variables; each worker call
            # runs in its own copy of the caller's context.
            context = copy_context()
            self._queued.append(
                (f.id, self._executor.submit(context.run, _load_delete_positions, [f]))
            )


def _live_window(
    committed_at: dict[uuid.UUID, datetime], begin_id: uuid.UUID, end_id: uuid.UUID | None
) -> tuple[datetime, datetime | None] | None:
    """(opens, closes) commit times of a file, or None when it is live at no snapshot."""
    begin_at = committed_at.get(begin_id)
    if begin_at is None:
        return None  # begin transaction unknown: a time-travel read never sees it
    end_at = committed_at.get(end_id) if end_id is not None else None
    if end_at is not None and end_at <= begin_at:
        return None
    return begin_at, end_at


class _LiveCountSweep:
    """Live data files and the union of their live delete positions, kept incrementally.

    ``count()`` equals ``true_row_count`` over the same live file set: each live
    data file's rows minus the distinct positions its live delete files remove.
    Opening a delete file unions its positions in; closing one rebuilds only
    the data files it targeted.
    """

    def __init__(self) -> None:
        self._data_rows: dict[uuid.UUID, int] = {}
        self._delete_positions: dict[uuid.UUID, Mapping[uuid.UUID, np.ndarray]] = {}
        self._deletes_by_target: defaultdict[uuid.UUID, set[uuid.UUID]] = defaultdict(set)
        self._removed: dict[uuid.UUID, np.ndarray] = {}
        self._contribution: dict[uuid.UUID, int] = {}
        self._total = 0
        self._dirty: set[uuid.UUID] = set()
        self._rebuild: set[uuid.UUID] = set()

    def open_data(self, file_id: uuid.UUID, rows: int) -> None:
        self._data_rows[file_id] = rows
        self._dirty.add(file_id)

    def close_data(self, file_id: uuid.UUID) -> None:
        self._data_rows.pop(file_id, None)
        self._dirty.add(file_id)

    def open_delete(self, delete_id: uuid.UUID, positions: Mapping[uuid.UUID, np.ndarray]) -> None:
        import numpy as np

        self._delete_positions[delete_id] = positions
        for target, buffer in positions.items():
            self._deletes_by_target[target].add(delete_id)
            current = self._removed.get(target)
            self._removed[target] = buffer if current is None else np.union1d(current, buffer)
            self._dirty.add(target)

    def close_delete(self, delete_id: uuid.UUID) -> None:
        for target in self._delete_positions.pop(delete_id, {}):
            self._deletes_by_target[target].discard(delete_id)
            self._rebuild.add(target)
            self._dirty.add(target)

    def count(self) -> int:
        import numpy as np

        for target in self._rebuild:
            buffers = [self._delete_positions[d][target] for d in self._deletes_by_target[target]]
            if buffers:
                self._removed[target] = (
                    buffers[0] if len(buffers) == 1 else np.unique(np.concatenate(buffers))
                )
            else:
                self._removed.pop(target, None)
                del self._deletes_by_target[target]
        self._rebuild.clear()
        for file_id in self._dirty:
            rows = self._data_rows.get(file_id)
            removed = self._removed.get(file_id)
            new = 0 if rows is None else max(0, rows - (0 if removed is None else len(removed)))
            self._total += new - self._contribution.pop(file_id, 0)
            if rows is not None:
                self._contribution[file_id] = new
        self._dirty.clear()
        return self._total


def candidate_tables(session: Session) -> list[tuple[uuid.UUID, uuid.UUID | None]]:
    """(table, owning branch) where two delete files (live or ended) ever targeted one data file.

    Only an overlap can make data-minus-delete counts low, and upsert delete
    files record their targets in ``metadata_json["deleted_files"]``, so no
    delete blob is read to find them. Plain SQL, so every branch's tables are
    seen whatever branch scope is selected; each table is then planned in its
    own branch scope.
    """
    rows = session.execute(
        text(
            "SELECT f.datatable_id, t.project_branch_id, f.metadata_json "
            "FROM data_table_files f JOIN data_tables t ON t.id = f.datatable_id "
            "WHERE f.content = :delete"
        ),
        {"delete": CONTENT_DELETE},
    ).all()
    seen: dict[tuple[uuid.UUID, str], int] = {}
    tables: dict[uuid.UUID, uuid.UUID | None] = {}
    for datatable_id, branch_id, metadata in rows:
        targets = (metadata or {}).get("deleted_files")
        if not isinstance(targets, dict):
            # Older delete files without a target record: decide by recount.
            tables[datatable_id] = branch_id
            continue
        for target in targets:
            key = (datatable_id, str(target))
            seen[key] = seen.get(key, 0) + 1
            if seen[key] > 1:
                tables[datatable_id] = branch_id
    return sorted(tables.items(), key=lambda item: str(item[0]))


def plan_table(
    session: Session, datatable_id: uuid.UUID, branch_id: uuid.UUID | None
) -> CountRepair | None:
    """Recorded vs true counts for one table; None when every count is right."""
    with selected_branch_scope(branch_id):
        return _plan_table(session, datatable_id, branch_id)


def _plan_table(
    session: Session, datatable_id: uuid.UUID, branch_id: uuid.UUID | None
) -> CountRepair | None:
    dt = session.get(DataTable, datatable_id)
    if dt is None or dt.storage_format == STORAGE_FORMAT_ICEBERG or dt.live_transaction_id is None:
        return None
    stats = session.get(DataTableStats, dt.id)
    with datatable_storage_scope(dt.tenant_id):
        repair = CountRepair(
            datatable_id=dt.id,
            branch_id=branch_id,
            display_name=dt.display_name,
            head_recorded=int(stats.record_count) if stats is not None else 0,
            head_true=true_row_count(session, dt, None),
        )
        txs = session.exec(
            select(DataTableTransaction)
            .where(DataTableTransaction.datatable_id == dt.id)
            .order_by(col(DataTableTransaction.committed_at), col(DataTableTransaction.id))
        ).all()
        true_counts = historical_true_counts(session, dt, txs)
        for tx in txs:
            if tx.iceberg_snapshot_id is not None:
                continue
            true = true_counts[tx.id]
            if tx.effective_row_count != true:
                repair.transactions.append((tx.id, tx.effective_row_count, true))
    return repair if repair.head_wrong or repair.transactions else None


def apply_table(session: Session, repair: CountRepair) -> dict:
    """Compact the head when its count is wrong, then correct historical counts.

    Runs in the table's branch scope. Compaction commits its own groups; the
    caller commits the history corrections.
    """
    with selected_branch_scope(repair.branch_id):
        return _apply_table(session, repair)


def _apply_table(session: Session, repair: CountRepair) -> dict:
    from backend.core.tables.transactions.compaction import compact_datatable

    dt = session.get(DataTable, repair.datatable_id)
    if dt is None:
        return {"skipped": "table no longer visible"}
    written: dict = {"compacted": False, "transactions_corrected": 0}
    if repair.head_wrong:
        result = compact_datatable(session, datatable_id=dt.id)
        session.commit()
        written["compacted"] = result.skipped_reason is None
        written["compaction_skipped_reason"] = result.skipped_reason
    for tx_id, recorded, true in repair.transactions:
        tx = session.get(DataTableTransaction, tx_id)
        # Only rows still holding the planned value: a count changed meanwhile is left alone.
        if tx is not None and tx.effective_row_count == recorded:
            tx.effective_row_count = true
            session.add(tx)
            written["transactions_corrected"] += 1
    session.flush()
    stats = session.get(DataTableStats, dt.id)
    with datatable_storage_scope(dt.tenant_id):
        written["head_true_after"] = true_row_count(session, dt, None)
    written["head_recorded_after"] = int(stats.record_count) if stats is not None else None
    return written


__all__ = [
    "CountRepair",
    "apply_table",
    "candidate_tables",
    "historical_true_counts",
    "plan_table",
    "true_row_count",
]
