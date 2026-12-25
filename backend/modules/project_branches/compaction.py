"""Fold a merged member's rows into base, in short throttled transactions.

A member joined Main by one ``project_main_members`` row; its rows count as
Main while they carry its label (docs/architecture/project-branch-layered-main.md).
Compaction relabels them ``member -> NULL`` table by table, then purges the
member's branch history and marks it ``compacted``. Nothing reads the label as
content, so Main is identical at every batch boundary (I5), no fingerprint
changes (I4), and a relabel that meets a Main row with the same natural key is
an I2 violation that pauses the member instead of guessing.

Per table the work is a heap pass (``relabel_heap_range``, cursor in
``project_main_compaction_cursors.next_block``) followed by a revisit pass
through the label index for rows the heap pass skipped or that a Main update
moved behind its cursor. Each batch commits, so cancel, lease loss and a
crash all resume from the cursor. ``CompactionPacer`` sizes each batch and
decides how long to wait after it (compaction_pacing.py).
"""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.project_branches.merge_classes import LAYERED_TABLES
from backend.modules.project_branches.compaction_batches import (
    BatchResult,
    begin_batch,
    estimated_labelled_rows,
    has_labelled_rows,
    heap_blocks,
    index_count,
    relabel_by_label,
    relabel_heap_range,
)
from backend.modules.project_branches.compaction_governor import estimated_ios
from backend.modules.project_branches.compaction_pacing import CompactionPacer

logger = logging.getLogger(__name__)

#: Heap blocks one batch scans, adapted to how dense the member's rows are.
MIN_SPAN_BLOCKS = 64
INITIAL_SPAN_BLOCKS = 1_024
MAX_SPAN_BLOCKS = 16_384
#: Consecutive lock timeouts on one table before the run gives up its slice.
MAX_LOCK_RETRIES = 20
LOCK_BACKOFF_SECONDS = 2.0
_UNIQUE_VIOLATION = "23505"
_LOCK_NOT_AVAILABLE = "55P03"


class CompactionUniqueViolation(RuntimeError):
    """A relabel met a Main row with the same natural key (invariant I2)."""

    def __init__(self, table: str, detail: str) -> None:
        super().__init__(f"{table}: {detail}")
        self.table = table
        self.detail = detail


class CompactionLockTimeout(RuntimeError):
    """A table stayed locked through every retry; the next run resumes."""


@dataclass
class CompactionSettings:
    io_per_index_entry: float
    lock_timeout: timedelta = timedelta(seconds=1)
    statement_timeout: timedelta = timedelta(minutes=2)
    lock_retries: int = MAX_LOCK_RETRIES
    lock_backoff_seconds: float = LOCK_BACKOFF_SECONDS


@dataclass
class CompactionProgress:
    """Rows relabelled and remaining per table, for the run row and ``/metrics``."""

    tables: dict[str, dict[str, int]] = field(default_factory=dict)
    started: float = field(default_factory=time.monotonic)
    relabelled_this_run: int = 0

    def add(self, table: str, rows: int) -> None:
        entry = self.tables.setdefault(table, {"relabelled": 0, "remaining": 0})
        entry["relabelled"] += rows
        entry["remaining"] = max(entry["remaining"] - rows, 0)
        self.relabelled_this_run += rows

    @property
    def relabelled(self) -> int:
        return sum(entry["relabelled"] for entry in self.tables.values())

    def finish(self, table: str) -> None:
        """``table`` has no labelled rows left, whatever the planned estimate said."""

        if table in self.tables:
            self.tables[table]["remaining"] = 0

    @property
    def remaining(self) -> int:
        return sum(entry["remaining"] for entry in self.tables.values())

    def as_json(self, *, throttled_seconds: float) -> dict[str, Any]:
        elapsed = max(time.monotonic() - self.started, 1e-6)
        rate = self.relabelled_this_run / elapsed
        return {
            "tables": {name: dict(entry) for name, entry in sorted(self.tables.items())},
            "rows_relabelled": self.relabelled,
            "rows_remaining": self.remaining,
            "rows_per_second": round(rate, 3),
            "eta_seconds": round(self.remaining / rate) if rate > 0 else None,
            "throttled_seconds": round(throttled_seconds, 3),
        }


@dataclass
class CompactionHooks:
    """What the run supplies: stop, report, and fence each commit."""

    checkpoint: Callable[[], None]
    publish: Callable[[str, CompactionProgress], None]
    commit_fence: Callable[[Session], None]
    pacer: CompactionPacer
    sleep: Callable[[float], None] = time.sleep


def member_main_tables() -> list[str]:
    """Every layered table whose member rows belong to Main."""
    return sorted(LAYERED_TABLES)


def read_member(session: Session, branch_id: uuid.UUID, *, lock: bool = False) -> Any:
    return session.execute(
        text(
            "SELECT main_member.branch_id, main_member.state, main_member.tenant_id "
            "FROM project_main_members main_member "
            f"WHERE main_member.branch_id = :branch{' FOR UPDATE OF main_member' if lock else ''}"
        ),
        {"branch": branch_id},
    ).one_or_none()


def compacted_member_tables(session: Session, branch_id: uuid.UUID) -> frozenset[str]:
    """The member's Main tables, once none of them holds a row with its label.

    The purge of a fully compacted member skips these tables: a row that
    appears there with the member's label after compaction is Main's, not
    branch history.
    """

    member = read_member(session, branch_id)
    if member is None:
        raise ValueError("not a Main member")
    tables = member_main_tables()
    remaining = [table for table in tables if has_labelled_rows(session, table, branch_id)]
    if remaining:
        raise ValueError(f"member is not fully compacted: rows remain in {', '.join(remaining)}")
    return frozenset(tables)


def ensure_cursors(session: Session, branch_id: uuid.UUID, tables: list[str]) -> dict[str, Any]:
    session.execute(
        text(
            "INSERT INTO project_main_compaction_cursors "
            "(branch_id, table_name, tenant_id, created_at, updated_at) "
            "SELECT :branch, name, member.tenant_id, now(), now() "
            "FROM unnest(CAST(:tables AS text[])) AS name, project_main_members member "
            "WHERE member.branch_id = :branch "
            "ON CONFLICT (branch_id, table_name) DO NOTHING"
        ),
        {"branch": branch_id, "tables": tables},
    )
    rows = session.execute(
        text(
            "SELECT table_name, next_block, rows_relabelled, finished_at, revisiting "
            "FROM project_main_compaction_cursors WHERE branch_id = :branch"
        ),
        {"branch": branch_id},
    ).all()
    return {row.table_name: row for row in rows}


def _save_cursor(
    session: Session,
    branch_id: uuid.UUID,
    table: str,
    *,
    next_block: int,
    rows: int,
    revisiting: bool,
    finished: bool = False,
) -> None:
    session.execute(
        text(
            "UPDATE project_main_compaction_cursors SET next_block = :next_block, "
            "rows_relabelled = rows_relabelled + :rows, revisiting = :revisiting, "
            "finished_at = CASE WHEN :finished THEN now() END, updated_at = now() "
            "WHERE branch_id = :branch AND table_name = :table"
        ),
        {
            "branch": branch_id,
            "table": table,
            "next_block": next_block,
            "rows": rows,
            "revisiting": revisiting,
            "finished": finished,
        },
    )


def _sqlstate(error: DBAPIError) -> str | None:
    original = getattr(error, "orig", None)
    return getattr(original, "sqlstate", None) or getattr(original, "pgcode", None)


@dataclass
class _TableState:
    next_block: int
    revisiting: bool
    span: int = INITIAL_SPAN_BLOCKS
    lock_failures: int = 0


def _run_batch(
    session: Session,
    branch_id: uuid.UUID,
    table: str,
    state: _TableState,
    limit: int,
    max_span: int = MAX_SPAN_BLOCKS,
) -> tuple[BatchResult, int, bool | None]:
    """One relabel statement: the result, blocks scanned, and whether the table is done.

    ``None`` for done means the revisit found member rows but every one of
    them is held by a writer. ``max_span`` caps the blocks one batch scans,
    so a paced-down batch stays short on a sparse table too.
    """

    if not state.revisiting:
        end = heap_blocks(session, table)
        if state.next_block >= end:
            state.revisiting = True
            return BatchResult(), 0, False
        high = min(state.next_block + min(state.span, max_span), end)
        result = relabel_heap_range(
            session, table, branch_id, first_block=state.next_block, end_block=high, limit=limit
        )
        scanned = high - state.next_block
        if result.rows >= limit and result.last_block is not None:
            # The range held more than one batch: resume at the last block
            # touched (its relabelled rows no longer match) and scan less.
            state.next_block = max(result.last_block, state.next_block)
            state.span = max(state.span // 2, MIN_SPAN_BLOCKS)
        else:
            state.next_block = high
            state.span = min(state.span * 2, MAX_SPAN_BLOCKS)
        return result, scanned, False
    result = relabel_by_label(session, table, branch_id, limit=limit)
    if result.rows:
        return result, 0, False
    return result, 0, None if has_labelled_rows(session, table, branch_id) else True


def compact_table(
    session: Session,
    branch_id: uuid.UUID,
    table: str,
    cursor: Any,
    progress: CompactionProgress,
    settings: CompactionSettings,
    hooks: CompactionHooks,
) -> bool:
    """Relabel one table's member rows. True once none remain."""

    indexes = index_count(session, table)
    session.commit()
    state = _TableState(next_block=int(cursor.next_block), revisiting=bool(cursor.revisiting))
    while True:
        hooks.checkpoint()
        begin_batch(
            session,
            lock_timeout=settings.lock_timeout,
            statement_timeout=settings.statement_timeout,
        )
        before = _TableState(**vars(state))
        try:
            result, scanned, done = _run_batch(
                session,
                branch_id,
                table,
                state,
                hooks.pacer.batch_rows(),
                hooks.pacer.scaled(MAX_SPAN_BLOCKS, MIN_SPAN_BLOCKS),
            )
            _save_cursor(
                session,
                branch_id,
                table,
                next_block=state.next_block,
                rows=result.rows,
                revisiting=state.revisiting,
                finished=done is True,
            )
            hooks.commit_fence(session)
            session.commit()
        except DBAPIError as error:
            session.rollback()
            state = before
            code = _sqlstate(error)
            if code == _UNIQUE_VIOLATION:
                raise CompactionUniqueViolation(table, str(error.orig)) from error
            if code != _LOCK_NOT_AVAILABLE:
                raise
            state.lock_failures += 1
            if state.lock_failures > settings.lock_retries:
                raise CompactionLockTimeout(f"{table} stayed locked") from error
            hooks.sleep(settings.lock_backoff_seconds)
            continue
        if result.rows:
            # Only real progress clears the count; an empty revisit batch is a wait.
            state.lock_failures = 0
        progress.add(table, result.rows)
        hooks.publish(f"relabel_{table}", progress)
        ios = estimated_ios(
            rows=result.rows,
            index_count=indexes,
            blocks_scanned=scanned,
            io_per_index_entry=settings.io_per_index_entry,
        )
        hooks.pacer.after_batch(ios, hooks.checkpoint, blocks_read=ios + scanned)
        if done:
            return True
        if done is None:
            # Every remaining row is held by a writer: wait for it, bounded.
            state.lock_failures += 1
            if state.lock_failures > settings.lock_retries:
                return False
            hooks.sleep(settings.lock_backoff_seconds)


def plan_progress(
    session: Session, branch_id: uuid.UUID, cursors: dict[str, Any]
) -> CompactionProgress:
    progress = CompactionProgress()
    for table, cursor in cursors.items():
        remaining = (
            0
            if cursor.finished_at is not None
            else estimated_labelled_rows(session, table, branch_id)
        )
        progress.tables[table] = {
            "relabelled": int(cursor.rows_relabelled),
            "remaining": remaining,
        }
    return progress


__all__ = [
    "CompactionHooks",
    "CompactionLockTimeout",
    "CompactionProgress",
    "CompactionSettings",
    "CompactionUniqueViolation",
    "compact_table",
    "compacted_member_tables",
    "ensure_cursors",
    "member_main_tables",
    "plan_progress",
    "read_member",
]
