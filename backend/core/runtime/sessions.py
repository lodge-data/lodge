"""Sessions for run lifecycle work: bounded ones, and the heartbeat's own.

Two separate concerns, both of which were failures in production:

1. A run's own statements were unbounded. A single DELETE ran for 45 minutes
   holding row locks, and no ``lock_timeout`` meant a writer waited forever on
   a lock while holding every lock it had already taken. The repo already had
   the right pattern for migrations; it was simply never applied to workers.
2. The heartbeat shared the actor pool with the work it reports
   on, so a concurrent extraction batch could starve a healthy run's beat into
   a declared death. Liveness must not compete with the work it measures.
"""

from __future__ import annotations

import logging
import os
import threading
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager

from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlmodel import Session

from backend.core.runtime.contract import RunKind

logger = logging.getLogger(__name__)

SessionFactory = Callable[[], AbstractContextManager[Session]]

_heartbeat_engine: Engine | None = None
_heartbeat_engine_pid: int | None = None
_heartbeat_engine_lock = threading.Lock()
_progress_engine: Engine | None = None
_progress_engine_pid: int | None = None
_progress_engine_lock = threading.Lock()


def lifecycle_pool_limits(size: int, overflow: int, *, system: bool) -> tuple[int, int]:
    """Share the configured connection allowance between runtime and worker identities."""
    capacity = max(2, size + overflow)
    limit = (capacity + 1) // 2 if system else capacity // 2
    return 1, limit - 1


def heartbeat_engine() -> Engine:
    """The dedicated engine every heartbeat beats on.

    Tiny and separate on purpose. A beat is a single indexed UPDATE that takes
    about a millisecond, so one pooled connection serves every concurrent run
    in a worker process; the small overflow is there so one slow beat cannot
    make another run's beat wait for the pool and be declared dead. Sharing
    the actor pool is what made lease health a function of unrelated load.
    """

    from backend.core.middleware.principal_context import worker_system_access_active

    if worker_system_access_active():
        from backend.workers.lifecycle_database import lifecycle_engine

        return lifecycle_engine("heartbeat")
    global _heartbeat_engine, _heartbeat_engine_pid

    current_pid = os.getpid()
    with _heartbeat_engine_lock:
        if _heartbeat_engine is not None and _heartbeat_engine_pid == current_pid:
            return _heartbeat_engine
        from sqlmodel import create_engine

        from backend.config import settings
        from backend.core.clients.pg_keepalives import PG_KEEPALIVE_CONNECT_ARGS

        sync_url = settings.database_url.replace("+asyncpg", "")
        size, overflow = lifecycle_pool_limits(
            settings.worker_heartbeat_pool_size,
            settings.worker_heartbeat_max_overflow,
            system=False,
        )
        _heartbeat_engine = create_engine(
            sync_url,
            pool_size=size,
            max_overflow=overflow,
            pool_timeout=5,
            # A stale pooled connection here would surface as a lost lease,
            # which reclaims a live run. Reconnect instead.
            pool_pre_ping=True,
            pool_recycle=1800,
            connect_args=PG_KEEPALIVE_CONNECT_ARGS,
        )
        _heartbeat_engine_pid = current_pid
        return _heartbeat_engine


def progress_engine() -> Engine:
    """Return the process-local engine reserved for progress and cancellation.

    A materialization keeps one work connection checked out while an unrelated
    actor can occupy the other connection in the deliberately small worker
    pool. Progress and cancellation used that same pool, so the materializing
    thread could block at its own checkpoint even while the heartbeat stayed
    healthy. The worker connection budget has always reserved a distinct
    progress pool; this engine makes that reservation real.
    """

    from backend.core.middleware.principal_context import worker_system_access_active

    if worker_system_access_active():
        from backend.workers.lifecycle_database import lifecycle_engine

        return lifecycle_engine("progress")
    global _progress_engine, _progress_engine_pid

    current_pid = os.getpid()
    with _progress_engine_lock:
        if _progress_engine is not None and _progress_engine_pid == current_pid:
            return _progress_engine
        from sqlmodel import create_engine

        from backend.config import settings
        from backend.core.clients.pg_keepalives import PG_KEEPALIVE_CONNECT_ARGS

        sync_url = settings.database_url.replace("+asyncpg", "")
        size, overflow = lifecycle_pool_limits(
            settings.worker_progress_pool_size, settings.worker_progress_max_overflow, system=False
        )
        _progress_engine = create_engine(
            sync_url,
            pool_size=size,
            max_overflow=overflow,
            pool_timeout=5,
            pool_pre_ping=True,
            pool_recycle=1800,
            connect_args=PG_KEEPALIVE_CONNECT_ARGS,
        )
        _progress_engine_pid = current_pid
        return _progress_engine


#: Ceiling on a beat and on a progress write. Both are one indexed UPDATE by
#: primary key, so the only way either takes seconds is that somebody else
#: holds a lock on the run row -- a work transaction that flushed the row and
#: has not committed yet is the live example. Waiting past this is strictly
#: worse than failing: an unbounded beat parks a connection from a pool of
#: three, and three parked beats cost every run in the process its liveness,
#: which recovery then reads as three dead workers. Failing instead logs,
#: escalates, and retries on the next interval, well inside the lease TTL.
HEARTBEAT_STATEMENT_TIMEOUT_MS = 5_000
HEARTBEAT_LOCK_TIMEOUT_MS = 5_000


@contextmanager
def heartbeat_session() -> Iterator[Session]:
    """One short, bounded transaction on the dedicated engine."""

    with Session(heartbeat_engine()) as session:
        # SET LOCAL, so the ceiling dies with this transaction rather than
        # riding the pooled connection into the next beat's work.
        session.execute(text(f"SET LOCAL statement_timeout = '{HEARTBEAT_STATEMENT_TIMEOUT_MS}ms'"))
        session.execute(text(f"SET LOCAL lock_timeout = '{HEARTBEAT_LOCK_TIMEOUT_MS}ms'"))
        yield session


@contextmanager
def progress_session() -> Iterator[Session]:
    """One bounded progress/cancellation transaction on its reserved pool."""

    with Session(progress_engine()) as session:
        session.execute(text(f"SET LOCAL statement_timeout = '{HEARTBEAT_STATEMENT_TIMEOUT_MS}ms'"))
        session.execute(text(f"SET LOCAL lock_timeout = '{HEARTBEAT_LOCK_TIMEOUT_MS}ms'"))
        yield session


def apply_run_timeouts(session: Session, kind: RunKind) -> None:
    """Bound the current transaction's statements and lock waits.

    ``SET LOCAL`` on purpose: a plain ``SET`` outlives the transaction and
    rides the pooled connection into whatever checks it out next, which turns
    one run's tight ceiling into a silent ceiling on unrelated work. The
    tradeoff is that this reverts at COMMIT, so a worker that commits mid-run
    calls it again -- :func:`bounded_session` does that for the common case.
    """

    statement_ms = int(kind.statement_timeout.total_seconds() * 1000)
    lock_ms = int(kind.lock_timeout.total_seconds() * 1000)
    session.execute(text(f"SET LOCAL statement_timeout = '{statement_ms}ms'"))
    session.execute(text(f"SET LOCAL lock_timeout = '{lock_ms}ms'"))
    if kind.idle_in_transaction_timeout is not None:
        # The server kills backends idle in transaction (60s on Azure PG),
        # and this kind's phases legitimately idle mid-transaction through
        # long compute — a materialization could finish every row and then
        # die on its final SELECT this way. SET LOCAL keeps the widening
        # transaction-scoped.
        idle_ms = int(kind.idle_in_transaction_timeout.total_seconds() * 1000)
        session.execute(text(f"SET LOCAL idle_in_transaction_session_timeout = '{idle_ms}ms'"))


@contextmanager
def bounded_session(
    kind: RunKind,
    *,
    session_factory: SessionFactory,
) -> Iterator[Session]:
    """A session whose statements and lock waits are bounded by the kind."""

    with session_factory() as session:
        apply_run_timeouts(session, kind)
        yield session


__all__ = [
    "SessionFactory",
    "apply_run_timeouts",
    "bounded_session",
    "heartbeat_engine",
    "heartbeat_session",
    "progress_engine",
    "progress_session",
]
