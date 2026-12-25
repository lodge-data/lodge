"""Ceilings on how long a migration may wait for a lock, and how long one of its
statements may run.

Migration 0404 ran ``ALTER TABLE conversations DROP CONSTRAINT ...`` against production
with no ``lock_timeout``. It queued behind an already-open transaction, and in PostgreSQL
a *waiting* ACCESS EXCLUSIVE request blocks every lock request that arrives after it,
including plain SELECTs. So the table stayed readable only until the first reader queued
up behind the DDL, and then the API stopped answering. One blocked statement took the
platform down, and it stayed down until the statement was cancelled by hand.

The ceiling belongs on the migration connection rather than in each migration file,
because the migration that takes the app down is always the one nobody thought needed a
guard. A deploy that fails on a lock it could not take is a retry. A deploy that waits
forever on one is an outage.

``CREATE INDEX CONCURRENTLY`` is exempt, explicitly. It runs outside a transaction, it
legitimately waits on every transaction older than itself (that wait goes through the
lock manager, so ``lock_timeout`` cancels it), and an index build on a large table
legitimately runs longer than any ceiling worth setting for DDL.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from sqlalchemy import event
from sqlalchemy.engine import Connection, Engine

logger = logging.getLogger(__name__)

#: A migration that cannot take its lock inside this window is not going to take it
#: cheaply. DDL against an unblocked table acquires in microseconds; the only reason to
#: wait whole seconds is that somebody else holds a conflicting lock, and every reader
#: arriving behind us waits too. Yield well before the five-second worker progress and
#: heartbeat deadlines: matching their ceiling leaves no scheduling or transport margin
#: and can abort an entire atomic job. The normal deployment loop retries deferred DDL.
MIGRATION_LOCK_TIMEOUT_MS = 250

#: Per-statement ceiling, covering lock wait and execution together. Fifteen minutes is
#: far beyond anything in this repo's migration history (the heaviest backfills finish in
#: seconds) and far below the 45 minutes one unbounded statement spent holding row locks
#: on the night this guard was written. Migrations run inside a transaction, so a
#: statement cancelled here rolls back cleanly and the deploy retries rather than leaving
#: a half-applied schema. A migration that genuinely needs longer raises its own ceiling
#: with ``op.execute("SET LOCAL statement_timeout = '30min'")``, which reverts when that
#: migration's transaction ends.
MIGRATION_STATEMENT_TIMEOUT_MS = 15 * 60 * 1_000

#: Key under which the applied mode is remembered, scoped to the DBAPI connection because
#: that is the scope a session ``SET`` has.
_MODE_KEY = "lodge_migration_timeout_mode"
_OVERRIDE_KEY = "lodge_migration_timeout_override"
_BOUNDED = "bounded"
_EXEMPT = "exempt"

_TimeoutMode = tuple[str, int, int]

#: Statements that must run with no ceiling at all. Matched at the head of the statement
#: rather than anywhere in it, so the word CONCURRENTLY appearing in a comment or a string
#: literal inside an ALTER cannot buy that ALTER an exemption.
_CONCURRENT_DDL = re.compile(
    r"^\s*(?:"
    r"CREATE\s+(?:UNIQUE\s+)?INDEX"
    r"|DROP\s+INDEX"
    r"|REFRESH\s+MATERIALIZED\s+VIEW"
    # REINDEX takes an optional parenthesised option list, and CONCURRENTLY
    # follows the object-type keyword: REINDEX (VERBOSE) TABLE CONCURRENTLY t.
    r"|REINDEX(?:\s*\([^)]*\))?\s+(?:INDEX|TABLE|SCHEMA|DATABASE|SYSTEM)"
    r")\s+CONCURRENTLY\b",
    re.IGNORECASE,
)

#: The one CONCURRENTLY form where the keyword is at the tail rather than the
#: head: ALTER TABLE ... DETACH PARTITION ... CONCURRENTLY. Anchored at both
#: ends so the keyword still cannot be smuggled in from a comment or literal.
_CONCURRENT_DETACH = re.compile(
    r"^\s*ALTER\s+TABLE\b.*\bDETACH\s+PARTITION\b.*\bCONCURRENTLY\s*;?\s*$",
    re.IGNORECASE | re.DOTALL,
)

#: A DDL statement naming CONCURRENTLY that the patterns above did not match.
#: Restricted to DDL heads on purpose: an INSERT or UPDATE carrying the word in
#: a string literal is not a missed exemption, and warning about it would train
#: everyone to ignore the one warning that matters.
_UNCOVERED_CONCURRENT_DDL = re.compile(
    r"^\s*(?:CREATE|DROP|ALTER|REINDEX|REFRESH)\b.*\bCONCURRENTLY\b",
    re.IGNORECASE | re.DOTALL,
)


def statement_is_timeout_exempt(statement: str) -> bool:
    """True for the DDL that is allowed to wait: the CONCURRENTLY family.

    A statement that names CONCURRENTLY but matches no known form is bounded
    -- failing closed is right, since an unrecognised statement is exactly the
    kind that should not run without a ceiling -- but it is logged, because
    silently applying a 15-minute ceiling to an index build that legitimately
    takes longer is a failure nobody would think to look for here.
    """

    if _CONCURRENT_DDL.match(statement) is not None:
        return True
    if _CONCURRENT_DETACH.match(statement) is not None:
        return True
    if _UNCOVERED_CONCURRENT_DDL.match(statement):
        logger.warning(
            "statement names CONCURRENTLY but matches no known exempt form, so "
            "it will run under the migration statement ceiling: %s",
            statement.strip()[:200],
        )
    return False


def install_migration_timeouts(
    engine: Engine,
    *,
    lock_timeout_ms: int = MIGRATION_LOCK_TIMEOUT_MS,
    statement_timeout_ms: int = MIGRATION_STATEMENT_TIMEOUT_MS,
) -> None:
    """Bound every statement this engine issues, exempting CONCURRENTLY DDL.

    Applied per statement rather than once at connect time because the exemption has to
    switch on and off: an Alembic ``autocommit_block`` runs CONCURRENTLY DDL on the same
    session that ran the bounded DDL before it, and a session ``SET`` outlives the block.
    """

    @event.listens_for(engine, "before_cursor_execute")
    def _apply_timeouts(
        conn: Connection,
        cursor: Any,
        statement: str,
        parameters: Any,
        context: Any,
        executemany: bool,
    ) -> None:
        override = conn.info.get(_OVERRIDE_KEY)
        wanted: _TimeoutMode = override or (
            (_EXEMPT, 0, 0)
            if statement_is_timeout_exempt(statement)
            else (_BOUNDED, lock_timeout_ms, statement_timeout_ms)
        )
        if conn.info.get(_MODE_KEY) == wanted:
            return
        _, wanted_lock_timeout_ms, wanted_statement_timeout_ms = wanted
        cursor.execute(f"SET lock_timeout = '{wanted_lock_timeout_ms}ms'")
        cursor.execute(f"SET statement_timeout = '{wanted_statement_timeout_ms}ms'")
        conn.info[_MODE_KEY] = wanted

    # A plain ``SET`` is transactional: rolling back the transaction or savepoint that
    # issued it restores the previous value. Migration 0177 rolls a savepoint back by
    # design, and any migration that recovers from a failed statement can too, so the
    # remembered mode is dropped on rollback and the next statement re-applies the
    # ceiling instead of trusting a value the database has already discarded.
    @event.listens_for(engine, "rollback")
    def _forget_on_rollback(conn: Connection) -> None:
        conn.info.pop(_MODE_KEY, None)

    @event.listens_for(engine, "rollback_savepoint")
    def _forget_on_savepoint_rollback(conn: Connection, name: str, context: Any) -> None:
        conn.info.pop(_MODE_KEY, None)


@contextmanager
def bounded_concurrent_migration_ddl(
    connection: Connection,
    *,
    lock_timeout_ms: int,
    statement_timeout_ms: int,
) -> Iterator[None]:
    """Override the normal CONCURRENTLY exemption without desynchronizing state.

    The timeout listener owns session ``SET`` state. Callers declare the
    desired bounded mode through ``Connection.info``; the listener applies it
    immediately before every statement and restores the default mode before
    the first statement after this block. No caller issues ``RESET`` behind
    the listener's cache.
    """

    if lock_timeout_ms <= 0 or statement_timeout_ms <= 0:
        raise ValueError("bounded concurrent migration timeouts must be positive")
    previous = connection.info.get(_OVERRIDE_KEY)
    connection.info[_OVERRIDE_KEY] = (_BOUNDED, lock_timeout_ms, statement_timeout_ms)
    try:
        yield
    finally:
        if previous is None:
            connection.info.pop(_OVERRIDE_KEY, None)
        else:
            connection.info[_OVERRIDE_KEY] = previous
