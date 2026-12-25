"""DDL on busy tables, one short transaction per step, retried on lock timeouts.

The migration connection gives up on any lock after ``MIGRATION_LOCK_TIMEOUT_MS``
(``backend/core/db/migration_timeouts.py``): a waiting ACCESS EXCLUSIVE or SHARE
ROW EXCLUSIVE request queues every later reader or writer behind it, so waiting
long is an outage. On a busy database, though, materializations hold row-exclusive
locks on the graph tables for a minute or more per transaction, so a single
attempt at ``CREATE TRIGGER`` or ``ALTER TABLE`` on those tables usually fails,
and inside one migration transaction a lock taken early is held while later
statements wait.

This helper runs each step in its own transaction (outside the migration's), so
no lock outlives its step, and retries a step whose lock was not granted within
the timeout until the writers holding it finish.

Some DDL needs ACCESS EXCLUSIVE no matter what (dropping a column, adding a
constraint). A read that runs for many seconds holds ACCESS SHARE for all of
it, so on a table customers read slowly the lock never comes free between
reads. After a step has waited a few seconds, the helper cancels the reads that
are blocking it: sessions holding only ACCESS SHARE on the step's tables whose
transaction has run longer than ``SLOW_READER_SECONDS``. Writers are never
cancelled; the helper keeps waiting for them as before. The client sees one
cancelled query and retries it.

A trigger is replaced with ``CREATE OR REPLACE TRIGGER``, never by dropping it
first: ``DROP TRIGGER`` takes ACCESS EXCLUSIVE, which waits for every reader,
and on a table that row security reads on every query a reader always holds
it. The replacement takes SHARE ROW EXCLUSIVE, which waits only for writers,
and swaps the definition atomically. Steps must be idempotent
(``CREATE OR REPLACE``, ``DROP ... IF EXISTS``, ``ADD COLUMN IF NOT EXISTS``):
a failed deploy re-runs the whole migration.
"""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Iterable, Sequence

import sqlalchemy as sa
from alembic.operations import Operations
from sqlalchemy.exc import OperationalError

logger = logging.getLogger(__name__)

#: About four minutes of attempts per step before the deploy gives up and retries
#: on its next tick: long enough to outlast a materialization's write phase.
LOCK_RETRY_ATTEMPTS = 480
LOCK_RETRY_PAUSE_SECONDS = 0.25
#: Readers older than this are cancelled once a step has waited
#: ``CANCEL_AFTER_ATTEMPTS`` attempts for its lock; shorter reads finish on their own.
SLOW_READER_SECONDS = 5
CANCEL_AFTER_ATTEMPTS = 8

_RELATION = re.compile(
    r"\b(?:ALTER\s+TABLE(?:\s+ONLY)?|ON|LOCK\s+TABLE|INDEX\s+(?:IF\s+EXISTS\s+)?)\s+([\w.]+)",
    re.I,
)

_DROP_TRIGGER = re.compile(r"^\s*DROP\s+TRIGGER\s+IF\s+EXISTS\s+(\w+)\s+ON\s+(\w+)", re.I)
_CREATE_TRIGGER = re.compile(r"^\s*CREATE\s+TRIGGER\s+(\w+)\b", re.I)
_DROP_THEN_CREATE = re.compile(
    r"^\s*DROP\s+TRIGGER\s+IF\s+EXISTS\s+(\w+)\s+ON\s+[\w.]+\s*;\s*"
    r"CREATE\s+TRIGGER\s+(\w+)\b(.*)$",
    re.I | re.S,
)


def _lock_not_available(exc: OperationalError) -> bool:
    return getattr(getattr(exc, "orig", None), "pgcode", None) == "55P03"


def trigger_steps(statements: Iterable[str]) -> list[str]:
    """Group each ``DROP TRIGGER IF EXISTS x ON t`` with the ``CREATE TRIGGER x`` after it.

    A replaced trigger must never be missing between the two statements, so the
    pair is one step; every other statement is a step of its own.
    """

    steps: list[str] = []
    pending: tuple[str, str] | None = None
    for statement in statements:
        drop = _DROP_TRIGGER.match(statement)
        create = _CREATE_TRIGGER.match(statement)
        if pending is not None and create is not None and create.group(1) == pending[0]:
            steps.append(f"{pending[1]};\n{statement}")
            pending = None
            continue
        if pending is not None:
            steps.append(pending[1])
            pending = None
        if drop is not None:
            pending = (drop.group(1), statement)
        else:
            steps.append(statement)
    if pending is not None:
        steps.append(pending[1])
    return steps


def replace_in_place(step: str) -> str:
    """Turn a drop-then-create of one trigger into ``CREATE OR REPLACE TRIGGER``."""

    pair = _DROP_THEN_CREATE.match(step)
    if pair is None or pair.group(1) != pair.group(2):
        return step
    return f"CREATE OR REPLACE TRIGGER {pair.group(2)}{pair.group(3)}"


def _relations(step: str) -> list[str]:
    return sorted({name.lower() for name in _RELATION.findall(step) if name.upper() != "ALL"})


def cancel_slow_readers(connection: sa.Connection, step: str) -> int:
    """Cancel reads holding a step's tables past ``SLOW_READER_SECONDS``; returns how many."""

    relations = _relations(step)
    if not relations:
        return 0
    cancelled = connection.execute(
        sa.text(
            "WITH targets AS (SELECT to_regclass(name) AS oid "
            "FROM unnest(CAST(:relations AS text[])) name), "
            "readers AS (SELECT DISTINCT l.pid FROM pg_locks l "
            "JOIN targets t ON l.relation = t.oid "
            "WHERE l.granted AND l.pid <> pg_backend_pid()) "
            "SELECT count(*) FILTER (WHERE CASE WHEN a.state = 'active' "
            "THEN pg_cancel_backend(a.pid) ELSE pg_terminate_backend(a.pid) END) "
            "FROM readers r "
            "JOIN pg_stat_activity a ON a.pid = r.pid "
            "WHERE a.backend_type = 'client backend' "
            "AND now() - a.xact_start > make_interval(secs => :seconds) "
            "AND NOT EXISTS (SELECT 1 FROM pg_locks w WHERE w.pid = r.pid AND w.granted "
            "AND w.locktype = 'relation' AND w.mode <> 'AccessShareLock')"
        ),
        {"relations": relations, "seconds": SLOW_READER_SECONDS},
    ).scalar_one()
    if cancelled:
        logger.info("cancelled %d slow read(s) blocking %s", cancelled, ", ".join(relations))
    return int(cancelled)


def execute_with_lock_retries(
    operations: Operations,
    steps: Sequence[str],
    *,
    attempts: int = LOCK_RETRY_ATTEMPTS,
    pause_seconds: float = LOCK_RETRY_PAUSE_SECONDS,
) -> None:
    """Run each step as its own transaction, retrying steps that hit the lock timeout.

    Callable from inside an ``autocommit_block`` too (a batched backfill): Alembic
    refuses to nest those blocks, and an autocommit connection already gives
    every step its own transaction.
    """

    bind = operations.get_bind()
    if bind.get_execution_options().get("isolation_level") == "AUTOCOMMIT":
        _run_steps(bind, steps, attempts=attempts, pause_seconds=pause_seconds)
        return
    with operations.get_context().autocommit_block():
        _run_steps(operations.get_bind(), steps, attempts=attempts, pause_seconds=pause_seconds)


def _run_steps(
    connection: sa.Connection, steps: Sequence[str], *, attempts: int, pause_seconds: float
) -> None:
    for step in map(replace_in_place, steps):
        for attempt in range(1, attempts + 1):
            try:
                # One simple-query message: Postgres runs a multi-statement
                # string in autocommit mode as a single implicit transaction.
                connection.execute(sa.text(step))
                break
            except OperationalError as exc:
                if not _lock_not_available(exc) or attempt == attempts:
                    raise
                if attempt >= CANCEL_AFTER_ATTEMPTS:
                    cancel_slow_readers(connection, step)
                if attempt % 40 == 0:
                    logger.info(
                        "waiting for a lock (attempt %d/%d): %s",
                        attempt,
                        attempts,
                        step.strip().splitlines()[0][:120],
                    )
                time.sleep(pause_seconds)


__all__ = [
    "LOCK_RETRY_ATTEMPTS",
    "LOCK_RETRY_PAUSE_SECONDS",
    "SLOW_READER_SECONDS",
    "cancel_slow_readers",
    "execute_with_lock_retries",
    "replace_in_place",
    "trigger_steps",
]
