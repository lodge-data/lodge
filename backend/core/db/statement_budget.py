"""A hard bound on the database work of one unit of work: per statement and in total.

Inside :func:`statement_budget`, every Postgres statement on every connection
runs under ``statement_timeout``, set transaction-locally
(``set_config(..., true)``), no higher than the per-statement bound and no
higher than what is left of the overall budget. A statement started once the
overall budget is spent is refused with :class:`StatementBudgetExceeded`
before it reaches the server.

An optional transaction-local idle timeout also lets PostgreSQL close a
transaction if its caller stops issuing statements without releasing it.

Code inside the budget may lower the timeout (``bounded_statement``), but it
cannot raise it: a statement that sets ``statement_timeout`` (``SET LOCAL``,
``set_config``) is followed at once by a clamp back under the budget. That is
how the anonymous reads of a public app stay bounded while reusing handlers
that raise their own budgets for signed-in callers.

A gateway request carries a second, outer bound (:func:`request_db_scope`):
the per-statement and total limits of the proxy deadline it is served under,
which also lets the request cancel the statements it is running when its
caller disconnects. Once the response has started the total limit lifts (the
gateway's read timeout then restarts with every chunk), and once the response
is complete the scope no longer applies at all, so background work that
inherits the request's context keeps its own budgets.

The listeners are inert outside a budget, so no other request pays for them.
Autocommit connections are not bounded: a transaction-local setting does not
outlive their statement, and no budgeted path uses them.
"""

from __future__ import annotations

import logging
import math
import re
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any

from sqlalchemy import event
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.pool import Pool
from sqlalchemy.sql.elements import ReleaseSavepointClause, RollbackToSavepointClause

logger = logging.getLogger(__name__)

#: The timeout last stamped on a connection's current transaction, in ms.
_STAMPED_KEY = "lodge_statement_budget_ms"
_IDLE_STAMPED_KEY = "lodge_idle_transaction_budget_ms"
#: Re-stamp once the remaining budget is this much below the stamped timeout,
#: so the timeout tightens as the deadline nears without a write per statement:
#: a tenth of the stamped timeout, no less than ``_RETIGHTEN_MS`` and no more
#: than ``_RETIGHTEN_MAX_MS``. A long request re-stamps about once a second, not
#: four times, and never overshoots its deadline by more than a second.
_RETIGHTEN_MS = 250
_RETIGHTEN_MAX_MS = 1_000


class StatementBudgetExceeded(RuntimeError):
    """The overall budget was spent before this statement could start."""


@dataclass(frozen=True)
class _Budget:
    statement_ms: int
    deadline: float
    idle_transaction_ms: int | None = None


_current: ContextVar[_Budget | None] = ContextVar("lodge_statement_budget", default=None)


class RequestDbScope:
    """The database bound of one gateway request, shared by every thread it uses.

    ``deadline`` is ``None`` once the response has started. A released scope
    (response complete) bounds and cancels nothing.
    """

    def __init__(self, *, statement_ms: int, total_seconds: float) -> None:
        if statement_ms <= 0 or total_seconds <= 0:
            raise ValueError("a request database budget must be positive")
        self.statement_ms = statement_ms
        self.deadline: float | None = time.monotonic() + total_seconds
        self._lock = threading.Lock()
        # psycopg2 connections running a statement for this request right now.
        self._running: set[Any] = set()
        self.cancelled = False
        self.released = False

    def response_started(self) -> None:
        self.deadline = None

    def release(self) -> None:
        with self._lock:
            self.released = True
            self._running.clear()

    def cancel(self) -> int:
        """Stop this request's database work: running statements now, later ones on start.

        Returns how many running statements were sent a cancel request.
        """
        with self._lock:
            if self.released:
                return 0
            self.cancelled = True
            running = list(self._running)
            # Cancelled under the lock: a connection leaves ``_running`` (and so
            # can return to the pool for another request) only after this ends.
            sent = 0
            for dbapi_connection in running:
                try:
                    dbapi_connection.cancel()
                    sent += 1
                except Exception:
                    # A connection that broke mid-statement has nothing left to stop.
                    logger.warning("Could not cancel a request's statement", exc_info=True)
        return sent

    def _enter(self, dbapi_connection: Any) -> None:
        # Checked again under the lock: a cancel that lands between the budget
        # check and this point must still stop the statement.
        with self._lock:
            if self.released:
                return
            if self.cancelled:
                raise StatementBudgetExceeded("the request's caller has gone")
            self._running.add(dbapi_connection)

    def _leave(self, dbapi_connection: Any) -> None:
        with self._lock:
            self._running.discard(dbapi_connection)


_request: ContextVar[RequestDbScope | None] = ContextVar("lodge_request_db_scope", default=None)


@contextmanager
def request_db_scope(*, statement_ms: int, total_seconds: float) -> Iterator[RequestDbScope]:
    """Bound one gateway request's database work; released when the block ends."""

    scope = RequestDbScope(statement_ms=statement_ms, total_seconds=total_seconds)
    token = _request.set(scope)
    try:
        yield scope
    finally:
        scope.release()
        _request.reset(token)


def _live_request() -> RequestDbScope | None:
    scope = _request.get()
    return None if scope is None or scope.released else scope


def _deadline(budget: _Budget | None, request: RequestDbScope | None) -> float:
    """The earliest total deadline in force, ``inf`` when there is none."""
    deadlines = [math.inf]
    if budget is not None:
        deadlines.append(budget.deadline)
    if request is not None and request.deadline is not None:
        deadlines.append(request.deadline)
    return min(deadlines)


def remaining_budget_seconds() -> float | None:
    """Time left in the current database budget, or None without a total deadline."""
    deadline = _deadline(_current.get(), _live_request())
    return None if math.isinf(deadline) else max(0.0, deadline - time.monotonic())


def capture_statement_budget() -> _Budget | None:
    """Capture the current absolute bound for a separate local process.

    The request scope folds into a plain budget: its connections and its
    cancellation belong to this process.
    """
    budget = _current.get()
    request = _live_request()
    if request is None:
        return budget
    idle = budget.idle_transaction_ms if budget is not None else None
    return _Budget(_statement_cap(budget, request), _deadline(budget, request), idle)


@contextmanager
def restored_statement_budget(budget: _Budget | None) -> Iterator[None]:
    """Restore a captured budget without extending its deadline."""
    outer = _current.get()
    if budget is not None and outer is not None:
        idle = [value for value in (budget.idle_transaction_ms, outer.idle_transaction_ms) if value]
        budget = _Budget(
            min(budget.statement_ms, outer.statement_ms),
            min(budget.deadline, outer.deadline),
            min(idle) if idle else None,
        )
    token = _current.set(budget or outer)
    try:
        yield
    finally:
        _current.reset(token)


@contextmanager
def statement_budget(
    *, statement_ms: int, total_seconds: float, idle_transaction_ms: int | None = None
) -> Iterator[None]:
    """Bound statements and optionally close transactions left idle too long.

    A budget entered inside another only tightens it: a handler that bounds
    itself for signed-in callers keeps a public app's stricter outer budget.
    """

    if idle_transaction_ms is not None and idle_transaction_ms <= 0:
        raise ValueError("idle_transaction_ms must be positive")
    budget = _Budget(statement_ms, time.monotonic() + total_seconds, idle_transaction_ms)
    outer = _current.get()
    if outer is not None:
        idle_limits = [
            limit
            for limit in (budget.idle_transaction_ms, outer.idle_transaction_ms)
            if limit is not None
        ]
        budget = _Budget(
            min(budget.statement_ms, outer.statement_ms),
            min(budget.deadline, outer.deadline),
            min(idle_limits) if idle_limits else None,
        )
    token = _current.set(budget)
    try:
        yield
    finally:
        _current.reset(token)


@contextmanager
def detached_from_caller() -> Iterator[None]:
    """Keep the current bounds, but stop a departed caller from cancelling this work.

    For work that must run to its recorded end once started. A gateway request
    cancels its statements when its caller disconnects, which is right for a
    read nobody will see. A write cut at an arbitrary statement instead keeps
    whatever an earlier commit made: an operation run committed as ``approved``
    and then cancelled mid-execution stays approved forever and refuses every
    later run on its target as "already open".

    The deadline and per-statement cap still apply. The request scope folds
    into a plain budget exactly as :func:`capture_statement_budget` does for a
    separate process, so only the disconnect cancellation is dropped.
    """

    with _outside_request(capture_statement_budget()):
        yield


#: Bounds for recording the outcome of work that already failed.
_FAILURE_RECORD_STATEMENT_MS = 5_000
_FAILURE_RECORD_TOTAL_SECONDS = 10.0


@contextmanager
def failure_record_budget() -> Iterator[None]:
    """A fresh, short bound for recording a failure, replacing the current one.

    The one place a budget is replaced rather than tightened. When the failure
    being recorded *is* the budget (deadline spent, caller gone), recording it
    under that same budget is refused too, and the outcome vanishes: the run
    keeps its pre-execution status and nothing reports why. Recording is a few
    small writes and a commit, bounded here on their own terms.
    """

    with _outside_request(
        _Budget(_FAILURE_RECORD_STATEMENT_MS, time.monotonic() + _FAILURE_RECORD_TOTAL_SECONDS)
    ):
        yield


@contextmanager
def _outside_request(budget: _Budget | None) -> Iterator[None]:
    """Run under ``budget`` alone: no request scope to bound or cancel the work."""

    request_token = _request.set(None)
    budget_token = _current.set(budget)
    try:
        yield
    finally:
        _current.reset(budget_token)
        _request.reset(request_token)


def _statement_cap(budget: _Budget | None, request: RequestDbScope | None) -> int:
    return min(b.statement_ms for b in (budget, request) if b is not None)


def _allowed_ms(budget: _Budget | None, request: RequestDbScope | None) -> int:
    if request is not None and request.cancelled:
        raise StatementBudgetExceeded("the request's caller has gone")
    allowed = _statement_cap(budget, request)
    deadline = _deadline(budget, request)
    if math.isinf(deadline):
        return allowed
    remaining = int((deadline - time.monotonic()) * 1000)
    if remaining <= 0:
        raise StatementBudgetExceeded("the request's database budget is spent")
    return min(allowed, remaining)


def _retighten_ms(stamped: int) -> int:
    return max(_RETIGHTEN_MS, min(stamped // 10, _RETIGHTEN_MAX_MS))


def _bounded(conn: Connection) -> Any | None:
    """The psycopg2 connection to bound, or ``None`` when this one is not."""

    dbapi_connection = conn.connection.dbapi_connection
    if dbapi_connection is None or not type(dbapi_connection).__module__.startswith("psycopg2"):
        return None
    if getattr(dbapi_connection, "autocommit", False):
        return None
    return dbapi_connection


def _set_timeout(dbapi_connection: Any, sql: str, value: str) -> None:
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute(sql, (value,))
    finally:
        cursor.close()


def apply_statement_budget(conn: Connection) -> None:
    """Apply the current budget before any direct DBAPI statement in a transaction."""
    budget = _current.get()
    request = _live_request()
    if budget is None and request is None:
        return
    dbapi_connection = _bounded(conn)
    if dbapi_connection is None:
        return
    allowed = _allowed_ms(budget, request)
    stamped = conn.info.get(_STAMPED_KEY)
    # Re-stamp upward too: a budget that replaces a tighter one
    # (``failure_record_budget``) or the end of an inner budget must not keep
    # running under the smaller timeout the earlier budget stamped.
    if stamped is None or allowed > stamped or stamped - allowed >= _retighten_ms(stamped):
        _set_timeout(
            dbapi_connection, "SELECT set_config('statement_timeout', %s, true)", f"{allowed}ms"
        )
        conn.info[_STAMPED_KEY] = allowed
    idle = budget.idle_transaction_ms if budget is not None else None
    stamped_idle = conn.info.get(_IDLE_STAMPED_KEY)
    if idle is not None and (stamped_idle is None or idle < stamped_idle):
        _set_timeout(
            dbapi_connection,
            "SELECT set_config('idle_in_transaction_session_timeout', "
            "CASE WHEN current_setting('idle_in_transaction_session_timeout')::interval = "
            "interval '0' OR current_setting('idle_in_transaction_session_timeout')::interval "
            "> budget.cap::interval THEN budget.cap ELSE "
            "current_setting('idle_in_transaction_session_timeout') END, true) "
            "FROM (SELECT %s::text AS cap) AS budget",
            f"{idle}ms",
        )
        conn.info[_IDLE_STAMPED_KEY] = idle


def _before_cursor_execute(
    conn: Connection, _cursor: Any, _statement: str, _parameters: Any, context: Any, _many: bool
) -> None:
    compiled = getattr(context, "compiled", None)
    if isinstance(
        getattr(compiled, "statement", None), (RollbackToSavepointClause, ReleaseSavepointClause)
    ):
        # Recovery must reach PostgreSQL even after a refused statement. A
        # timeout-setting query cannot run in its aborted subtransaction.
        return
    apply_statement_budget(conn)
    request = _live_request()
    if request is not None:
        dbapi_connection = _bounded(conn)
        if dbapi_connection is not None:
            request._enter(dbapi_connection)


def _leave_request(conn: Connection | None) -> None:
    request = _request.get()
    if request is None or conn is None or conn.invalidated:
        return
    dbapi_connection = conn.connection.dbapi_connection
    if dbapi_connection is not None:
        request._leave(dbapi_connection)


# A statement that may have changed a timeout the budget owns.
_TIMEOUT_SETTING = re.compile(r"idle_in_transaction_session_timeout|statement_timeout", re.I)

# Lowers a timeout the statement just set (or cleared, ``0``) to the budget.
_CLAMP_SQL = """
SELECT set_config(
  'statement_timeout',
  CASE
    WHEN current_setting('statement_timeout') = '0'
      OR current_setting('statement_timeout')::interval > %(cap)s::interval
    THEN %(cap)s
    ELSE current_setting('statement_timeout')
  END,
  true
)
"""


def _after_cursor_execute(conn: Connection, _cursor: Any, statement: str, *_args: Any) -> None:
    _leave_request(conn)
    budget = _current.get()
    request = _live_request()
    if budget is None and request is None:
        return
    mentions = set(_TIMEOUT_SETTING.findall(statement))
    if not mentions:
        return
    mentioned = {mention.lower() for mention in mentions}
    if (
        budget is not None
        and budget.idle_transaction_ms is not None
        and "idle_in_transaction_session_timeout" in mentioned
    ):
        conn.info.pop(_IDLE_STAMPED_KEY, None)
        apply_statement_budget(conn)
    if "statement_timeout" not in mentioned:
        return
    dbapi_connection = _bounded(conn)
    if dbapi_connection is None:
        return
    allowed = conn.info.get(_STAMPED_KEY) or _allowed_ms(budget, request)
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute(_CLAMP_SQL, {"cap": f"{allowed}ms"})
    finally:
        cursor.close()


def _leave_on_error(context: Any) -> None:
    _leave_request(context.connection)


def _forget(conn: Connection, *_args: Any) -> None:
    # The setting ends with the transaction (or reverts with a savepoint).
    if not conn.invalidated:
        conn.info.pop(_STAMPED_KEY, None)
        conn.info.pop(_IDLE_STAMPED_KEY, None)


def _forget_on_checkin(dbapi_connection: Any, connection_record: Any) -> None:
    # A connection back in the pool belongs to no request: a later cancel of the
    # request that used it must never reach the next request's statement.
    request = _request.get()
    if request is not None and dbapi_connection is not None:
        request._leave(dbapi_connection)
    # The pool's own reset ends the transaction without a ``rollback`` event;
    # the record (and its ``info``) outlives it into the next checkout.
    if connection_record is not None:
        connection_record.info.pop(_STAMPED_KEY, None)
        connection_record.info.pop(_IDLE_STAMPED_KEY, None)


event.listen(Engine, "before_cursor_execute", _before_cursor_execute)
event.listen(Engine, "after_cursor_execute", _after_cursor_execute)
event.listen(Engine, "handle_error", _leave_on_error)
for _transaction_end in ("commit", "rollback", "rollback_savepoint"):
    event.listen(Engine, _transaction_end, _forget)
event.listen(Pool, "checkin", _forget_on_checkin)


def is_statement_timeout(exc: BaseException) -> bool:
    """A cancellation by ``statement_timeout`` (SQLSTATE 57014)."""

    return getattr(getattr(exc, "orig", None), "pgcode", None) == "57014"


__all__ = [
    "RequestDbScope",
    "StatementBudgetExceeded",
    "detached_from_caller",
    "failure_record_budget",
    "is_statement_timeout",
    "remaining_budget_seconds",
    "request_db_scope",
    "statement_budget",
]
