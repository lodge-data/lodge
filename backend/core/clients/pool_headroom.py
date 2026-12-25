"""Spare-connection accounting for code that fans out beyond its session.

A worker's SQL pool is deliberately bounded (``backend.workers.capacity``).
Any code that opens extra connections on the caller's engine, such as the
sharded new-entity value inserts or the threaded relationship bundle side
write, must first ask whether the pool can serve them. Blocking on a
checkout that can never succeed surfaces as ``QueuePool limit of size 1
overflow 0 reached, connection timed out`` after the pool timeout.
"""

from __future__ import annotations

import sys

from sqlalchemy import Engine
from sqlalchemy.pool import NullPool
from sqlmodel import Session

#: Connections a pool without an upper bound can hand out.
UNBOUNDED = sys.maxsize


def pool_connection_capacity(engine: Engine) -> int:
    """Return the configured checkout capacity for a SQLAlchemy engine."""

    pool = engine.pool
    if isinstance(pool, NullPool):
        return UNBOUNDED
    size = getattr(pool, "size", None)
    max_overflow = getattr(pool, "_max_overflow", None)
    if size is None or max_overflow is None:
        return 0
    return UNBOUNDED if max_overflow < 0 else int(size()) + int(max_overflow)


def spare_pool_connections(engine: Engine, *, caller_holds_connection: bool) -> int:
    """Return how many extra connections the engine's pool can hand out now.

    ``QueuePool`` exposes ``size()``, ``_max_overflow`` and ``checkedout()``;
    the spare count is the capacity minus the connections already lent out.
    When the caller's session has not yet checked out its own connection
    (no transaction open) one is reserved for it. ``NullPool`` opens one
    backend per connect and is unbounded; any other pool is treated as
    having nothing to spare.
    """

    if isinstance(engine.pool, NullPool):
        return UNBOUNDED
    capacity = pool_connection_capacity(engine)
    if capacity == 0:
        return 0
    checkedout = getattr(engine.pool, "checkedout", None)
    if checkedout is None:
        return 0
    held = int(checkedout()) + (0 if caller_holds_connection else 1)
    return max(0, capacity - held)


def per_thread_pool_headroom(session: Session) -> int:
    """Spare connections this session's thread may claim without starving siblings.

    Actor threads in one worker process share the pool and decide
    independently, so the live spare count is split evenly across the
    configured threads: two concurrent runs that both see the same headroom
    cannot together oversubscribe it.
    """

    from backend.config import settings

    spare = spare_pool_connections(
        session.get_bind().engine,
        caller_holds_connection=session.in_transaction(),
    )
    return spare // max(1, int(settings.worker_threads))


__all__ = [
    "UNBOUNDED",
    "per_thread_pool_headroom",
    "pool_connection_capacity",
    "spare_pool_connections",
]
