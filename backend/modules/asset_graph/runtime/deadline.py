"""One monotonic deadline and SQL telemetry scope for an asset-graph run."""

from __future__ import annotations

import contextvars
import logging
import time
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Iterator, Protocol

from sqlalchemy import event
from sqlalchemy.engine import Engine
from sqlalchemy.exc import ResourceClosedError
from sqlalchemy.orm import Session as OrmSession
from sqlalchemy.pool import Pool
from sqlmodel import Session

logger = logging.getLogger(__name__)


class GraphExecutionCancelled(Exception):
    """The operator cancelled the graph execution."""


class GraphExecutionDeadlineExceeded(Exception):
    """The one graph execution budget expired."""


class GraphStatementTimeout(Exception):
    """One graph statement hit the per-statement cap with budget to spare."""


# One bounded statement may legitimately scan millions of rows. Four minutes
# leaves room for closeout and retries inside the graph budget while still
# turning a pathological plan into a retryable failure that names itself. The
# cap belongs here, next to the deadline, because the per-statement hook below
# is what would otherwise hand a single statement the entire remaining budget.
GRAPH_STATEMENT_TIMEOUT_MS = 240_000
GRAPH_LOCK_TIMEOUT_MS = 15_000


class GraphExecutionProgress(Protocol):
    """What ``graph_execution_scope`` asks of the object it binds to a session.

    Both hooks are called for every statement the scoped session runs, so an
    implementer that lacks one fails the build on its first query. Typing the
    contract makes the next missing method a mypy error, not a worker crash.
    """

    def record_sql(
        self,
        stage: str,
        sql: str,
        *,
        execute_db_wait_seconds: float = 0.0,
        fetch_db_wait_seconds: float = 0.0,
    ) -> None: ...

    def check_cancelled(self) -> None:
        """Raise ``GraphExecutionCancelled`` if the run was cancelled meanwhile."""
        ...


@dataclass
class GraphExecutionDeadline:
    """A monotonic deadline, optionally renewed by completed graph work."""

    expires_at: float
    wall_expires_at: float
    progress_timeout_seconds: float | None = None

    @classmethod
    def from_now(
        cls, seconds: float = 300.0, *, renew_on_progress: bool = False
    ) -> "GraphExecutionDeadline":
        seconds = max(0.001, float(seconds))
        return cls(
            expires_at=time.monotonic() + seconds,
            wall_expires_at=time.time() + seconds,
            progress_timeout_seconds=seconds if renew_on_progress else None,
        )

    def record_progress(self) -> None:
        """Extend an active progress budget; an expired run cannot revive itself."""
        self.check()
        if self.progress_timeout_seconds is not None:
            self.expires_at = time.monotonic() + self.progress_timeout_seconds
            self.wall_expires_at = time.time() + self.progress_timeout_seconds

    def remaining_seconds(self) -> float:
        return max(0.0, self.expires_at - time.monotonic())

    def remaining_ms(self) -> int:
        return max(1, int(self.remaining_seconds() * 1000))

    def check(self) -> None:
        if time.monotonic() >= self.expires_at:
            raise GraphExecutionDeadlineExceeded("graph execution deadline exceeded")


_DEADLINE_KEY = "_lodge_graph_execution_deadline"
_PROGRESS_KEY = "_lodge_graph_execution_progress"
_SESSION_KEY = "_lodge_graph_execution_session"
_ACTIVE_DEADLINE: contextvars.ContextVar[GraphExecutionDeadline | None] = contextvars.ContextVar(
    "lodge_active_graph_deadline", default=None
)
_ACTIVE_PROGRESS: contextvars.ContextVar[GraphExecutionProgress | None] = contextvars.ContextVar(
    "lodge_active_graph_progress", default=None
)
_ACTIVE_SESSION: contextvars.ContextVar[int | None] = contextvars.ContextVar(
    "lodge_active_graph_session", default=None
)
_STAGE: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "lodge_graph_sql_stage", default=None
)
_SQL_RECORD: contextvars.ContextVar["_SqlRecord | None"] = contextvars.ContextVar(
    "lodge_graph_sql_record", default=None
)
_SETTING_TIMEOUT: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "lodge_graph_sql_setting_timeout", default=False
)
_ACTIVE_STATEMENT: contextvars.ContextVar["_ActiveStatement | None"] = contextvars.ContextVar(
    "lodge_graph_active_statement", default=None
)


@dataclass(frozen=True)
class _ActiveStatement:
    """The statement the deadline hook most recently handed to the driver."""

    stage: str
    sql: str
    timeout_ms: int
    started_at: float

    def describe(self) -> str:
        elapsed = max(0.0, time.monotonic() - self.started_at)
        return f"stage {self.stage} after {elapsed:.1f}s (cap {self.timeout_ms}ms): {self.sql}"


def graph_statement_timeout_ms(deadline: GraphExecutionDeadline | None) -> int:
    """Bound one statement by the smaller of the run budget and the cap.

    A statement may never be given the whole remaining budget: that is how a
    single pathological plan consumes an entire run and reports nothing but
    "deadline exceeded". Capping it makes the statement fail while the run
    still has time to say which statement failed.
    """

    if deadline is None:
        return GRAPH_STATEMENT_TIMEOUT_MS
    return min(GRAPH_STATEMENT_TIMEOUT_MS, deadline.remaining_ms())


def _statement_summary(statement: str) -> str:
    collapsed = " ".join(statement.split())
    return collapsed[:200]


@dataclass
class _SqlRecord:
    progress: GraphExecutionProgress
    stage: str
    sql: str
    execute_seconds: float = 0.0

    def execute(self, seconds: float) -> None:
        self.execute_seconds += seconds
        self.progress.record_sql(
            self.stage,
            self.sql,
            execute_db_wait_seconds=seconds,
        )

    def fetch(self, seconds: float) -> None:
        self.progress.record_sql(
            self.stage,
            self.sql,
            fetch_db_wait_seconds=seconds,
        )


def _before_cursor_execute(
    connection: Any,
    cursor: Any,
    statement: str,
    parameters: Any,
    context: Any,
    executemany: bool,
) -> None:
    del parameters, executemany
    if _SETTING_TIMEOUT.get():
        return
    if connection.info.get(_SESSION_KEY) != _ACTIVE_SESSION.get():
        return
    deadline = connection.info.get(_DEADLINE_KEY)
    if deadline is None:
        return
    # Transaction cleanup must remain possible after cancellation or expiry.
    # This does not allow another work statement to bypass its deadline.
    if statement.lstrip().upper().startswith("ROLLBACK TO SAVEPOINT"):
        return
    deadline.check()
    statement_timeout_ms = graph_statement_timeout_ms(deadline)
    lock_timeout_ms = min(GRAPH_LOCK_TIMEOUT_MS, statement_timeout_ms)
    if statement.lstrip().upper().startswith("SET LOCAL"):
        return
    # A streaming result uses a psycopg named cursor, which may execute exactly
    # one statement. Running set_config on that cursor consumes it and makes the
    # actual graph SELECT fail. Use a separate driver cursor; the context guard
    # prevents this event handler from recursing on its own timeout statement.
    timeout_token = _SETTING_TIMEOUT.set(True)
    try:
        connection.exec_driver_sql(
            "SELECT set_config('statement_timeout', %s, true), "
            "set_config('lock_timeout', %s, true)",
            (f"{statement_timeout_ms}ms", f"{lock_timeout_ms}ms"),
        )
    finally:
        _SETTING_TIMEOUT.reset(timeout_token)
    _ACTIVE_STATEMENT.set(
        _ActiveStatement(
            stage=_STAGE.get() or "graph_sql",
            sql=_statement_summary(statement),
            timeout_ms=statement_timeout_ms,
            started_at=time.monotonic(),
        )
    )
    progress = connection.info.get(_PROGRESS_KEY)
    if progress is not None:
        stage = _STAGE.get() or "graph_sql"
        record = _SqlRecord(progress=progress, stage=stage, sql=stage)
        _SQL_RECORD.set(record)
        context._lodge_graph_sql_started = time.perf_counter()
        context._lodge_graph_sql_record = record


def _after_cursor_execute(
    connection: Any,
    cursor: Any,
    statement: str,
    parameters: Any,
    context: Any,
    executemany: bool,
) -> None:
    del connection, cursor, statement, parameters, executemany
    _record_execute_wait(context)


def _record_execute_wait(context: Any) -> None:
    started = getattr(context, "_lodge_graph_sql_started", None)
    record = getattr(context, "_lodge_graph_sql_record", None)
    if started is not None and record is not None:
        # An error can follow cursor execution; account for that execution once.
        context._lodge_graph_sql_started = None
        record.execute(time.perf_counter() - started)


def _handle_cursor_error(exception_context: Any) -> None:
    _record_execute_wait(exception_context.execution_context)


event.listen(Engine, "before_cursor_execute", _before_cursor_execute)
event.listen(Engine, "after_cursor_execute", _after_cursor_execute)
event.listen(Engine, "handle_error", _handle_cursor_error)


def _clear_graph_connection_info(dbapi_connection: Any, connection_record: Any) -> None:
    del dbapi_connection
    for key in (_SESSION_KEY, _DEADLINE_KEY, _PROGRESS_KEY):
        connection_record.info.pop(key, None)


event.listen(Pool, "checkin", _clear_graph_connection_info)


def _bind_graph_connection(session: OrmSession, transaction: Any, connection: Any) -> None:
    del transaction
    if _ACTIVE_SESSION.get() != id(session):
        return
    connection.info[_SESSION_KEY] = id(session)
    connection.info[_DEADLINE_KEY] = _ACTIVE_DEADLINE.get()
    connection.info[_PROGRESS_KEY] = _ACTIVE_PROGRESS.get()


event.listen(OrmSession, "after_begin", _bind_graph_connection)


def _clear_graph_transaction_info(session: OrmSession, transaction: Any) -> None:
    del session
    for entry in getattr(transaction, "_connections", {}).values():
        connection = entry[0] if isinstance(entry, tuple) else entry
        if connection.invalidated:
            # Pool check-in clears the record; touching info would reconnect
            # before the failed transaction has finished rolling back.
            continue
        try:
            info = connection.info
        except ResourceClosedError:
            # Session teardown may close the Connection before this event.
            # Pool check-in clears the same keys on the underlying record.
            continue
        if info is not None:
            info.pop(_SESSION_KEY, None)
            info.pop(_DEADLINE_KEY, None)
            info.pop(_PROGRESS_KEY, None)


event.listen(OrmSession, "after_transaction_end", _clear_graph_transaction_info)


@contextmanager
def graph_execution_scope(
    session: Session,
    deadline: GraphExecutionDeadline | None,
    progress: GraphExecutionProgress | None = None,
) -> Iterator[None]:
    """Bind deadline and progress to every connection used by ``session``."""

    if deadline is None:
        yield
        return
    deadline_token = _ACTIVE_DEADLINE.set(deadline)
    progress_token = _ACTIVE_PROGRESS.set(progress)
    session_token = _ACTIVE_SESSION.set(id(session))
    try:
        connection = session.connection()
        connection.info[_SESSION_KEY] = id(session)
        connection.info[_DEADLINE_KEY] = deadline
        connection.info[_PROGRESS_KEY] = progress
        deadline.check()
        yield
        deadline.check()
    except GraphExecutionDeadlineExceeded:
        raise
    except Exception as exc:
        if progress is not None:
            # A cancel that arrived mid-statement surfaces as a timeout or a
            # lock error; ask the run itself before reporting a failure. A
            # failing check (the database is the thing that just broke) must
            # not mask the original error.
            try:
                progress.check_cancelled()
            except GraphExecutionCancelled:
                raise
            except Exception:
                pass
        if deadline.remaining_seconds() <= 0:
            raise GraphExecutionDeadlineExceeded("graph execution deadline exceeded") from exc
        statement = _ACTIVE_STATEMENT.get()
        if statement is not None and _is_statement_timeout(exc):
            # Budget remains, so this is the per-statement cap firing. Name the
            # statement: "deadline exceeded" with no stage is what made three
            # production attempts unactionable.
            raise GraphStatementTimeout(
                f"graph statement exceeded its per-statement cap in {statement.describe()}"
            ) from exc
        raise
    finally:
        _SQL_RECORD.set(None)
        _ACTIVE_DEADLINE.reset(deadline_token)
        _ACTIVE_PROGRESS.reset(progress_token)
        _ACTIVE_SESSION.reset(session_token)


def _is_statement_timeout(exc: BaseException) -> bool:
    message = str(getattr(exc, "orig", exc))
    return "canceling statement due to statement timeout" in message


def _publish_stage_start(stage: str) -> None:
    """Make a stage visible before its first statement, not after its last.

    Telemetry is only written when Python calls ``report``, so a stage whose
    work is one very long statement published nothing between its start and its
    death. Announcing the stage on entry is what turns "the run is in layout"
    into "the run entered layout at 12:03 and has not left".
    """

    progress = _ACTIVE_PROGRESS.get()
    report = getattr(progress, "report", None)
    if report is None:
        return
    report(stage, current_sql=stage)


@contextmanager
def graph_sql_stage(stage: str) -> Iterator[None]:
    token = _STAGE.set(stage)
    try:
        _publish_stage_start(stage)
        yield
    except Exception:
        report = getattr(_ACTIVE_PROGRESS.get(), "report", None)
        if report is not None:
            try:
                report(stage, current_sql=stage, force=True, allow_expired_deadline=True)
            except Exception:
                # Failure telemetry must neither hide nor replace the work error.
                logger.warning("Failed to publish graph stage failure: %s", stage, exc_info=True)
        raise
    finally:
        _STAGE.reset(token)


def record_graph_fetch_wait(seconds: float, *, includes_execute: bool = False) -> None:
    """Record fetching, excluding an already-accounted cursor declaration."""
    record = _SQL_RECORD.get()
    if record is not None:
        if includes_execute:
            seconds -= record.execute_seconds
        record.fetch(max(0.0, seconds))


def active_graph_deadline() -> GraphExecutionDeadline | None:
    """Return the deadline for provider calls made inside graph scope."""
    return _ACTIVE_DEADLINE.get()


__all__ = [
    "GRAPH_LOCK_TIMEOUT_MS",
    "GRAPH_STATEMENT_TIMEOUT_MS",
    "GraphExecutionCancelled",
    "GraphExecutionDeadline",
    "GraphExecutionDeadlineExceeded",
    "GraphStatementTimeout",
    "active_graph_deadline",
    "graph_statement_timeout_ms",
    "graph_execution_scope",
    "graph_sql_stage",
    "record_graph_fetch_wait",
]
