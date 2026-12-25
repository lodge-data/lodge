"""The system pool override is independent of the user-principal pool."""

from types import SimpleNamespace

import pytest

from backend.core.clients.pg_keepalives import PG_KEEPALIVE_CONNECT_ARGS
from backend.workers import system_database


@pytest.mark.parametrize(("override", "expected"), [(None, 2), (3, 3)])
def test_system_pool_uses_override_or_existing_default(monkeypatch, override, expected):
    engine = object()
    created = []
    monkeypatch.setattr(system_database, "_engine", None)
    monkeypatch.setattr(system_database, "_engine_pid", None)
    monkeypatch.setattr(system_database, "require_system_access", lambda: None)
    monkeypatch.setattr(
        system_database,
        "settings",
        SimpleNamespace(
            worker_database_pool_size=2,
            worker_database_max_overflow=0,
            worker_system_database_pool_size=override,
        ),
    )

    def create(**kwargs):
        created.append(kwargs)
        return engine

    monkeypatch.setattr(system_database, "create_system_engine", create)
    assert system_database.get_system_engine() is engine
    assert system_database.get_system_engine() is engine
    assert created == [{"pool_size": expected, "max_overflow": 0}]


def test_system_engine_bounds_connection_time_and_retains_scope_guards(monkeypatch):
    engine = object()
    created = []
    listeners = []
    monkeypatch.setattr(system_database, "require_system_access", lambda: None)
    monkeypatch.setattr(system_database, "owner_database_url", lambda: "postgresql://db/test")
    monkeypatch.setattr(
        system_database, "create_engine", lambda url, **kw: created.append((url, kw)) or engine
    )
    monkeypatch.setattr(system_database.event, "listen", lambda *args: listeners.append(args))

    assert system_database.create_system_engine(pool_size=2, max_overflow=0) is engine
    assert created[0][1]["connect_args"] == {**PG_KEEPALIVE_CONNECT_ARGS, "connect_timeout": 10}
    assert created[0][1]["pool_use_lifo"] is True
    assert created[0][1]["pool_recycle"] == 300
    assert listeners == [
        (engine, "connect", system_database._check_role),
        (engine, "checkout", system_database._check_scope),
    ]
