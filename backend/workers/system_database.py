"""A bounded owner-role pool available only inside explicit system worker jobs."""

from __future__ import annotations

import os

from sqlalchemy import event
from sqlalchemy.engine import Engine
from sqlmodel import Session, create_engine

from backend.config import settings
from backend.core.clients.pg_keepalives import PG_KEEPALIVE_CONNECT_ARGS
from backend.core.db.role_validation import check_connection_role
from backend.core.db.urls import owner_database_url
from backend.workers.access_context import require_system_access

_engine: Engine | None = None
_engine_pid: int | None = None


def get_system_engine() -> Engine:
    require_system_access()
    global _engine, _engine_pid
    if _engine is None or _engine_pid != os.getpid():
        _engine = create_system_engine(
            pool_size=(
                settings.worker_system_database_pool_size or settings.worker_database_pool_size
            ),
            max_overflow=settings.worker_database_max_overflow,
        )
        _engine_pid = os.getpid()
    return _engine


def create_system_engine(*, pool_size: int, max_overflow: int, pool_timeout: int = 30) -> Engine:
    require_system_access()
    result = create_engine(
        owner_database_url(),
        pool_size=pool_size,
        max_overflow=max_overflow,
        pool_timeout=pool_timeout,
        pool_pre_ping=True,
        pool_recycle=300,
        pool_use_lifo=True,
        connect_args={**PG_KEEPALIVE_CONNECT_ARGS, "connect_timeout": 10},
    )
    event.listen(result, "connect", _check_role)
    event.listen(result, "checkout", _check_scope)
    return result


def _check_role(connection, record) -> None:
    require_system_access()
    check_connection_role(connection, system=True)


def _check_scope(connection, record, proxy) -> None:
    require_system_access()


def get_system_session() -> Session:
    return Session(get_system_engine())
