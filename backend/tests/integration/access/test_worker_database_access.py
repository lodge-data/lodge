"""Connection factories enforce their actual roles and the active worker scope."""

import pytest
from sqlalchemy import text
from sqlalchemy.engine import make_url

from backend.core.middleware.principal_context import request_principal_scope
from backend.tests.support.test_database import RUNTIME_ROLE
from backend.workers import access_context, system_database


@pytest.mark.asyncio
async def test_runtime_vector_factory_checks_its_real_role(
    monkeypatch, database_url, runtime_database_url
):
    from backend.config import settings
    from backend.core.vectors.pgvector import PgVectorStore

    monkeypatch.setattr(settings, "debug", False)
    owner_url = make_url(database_url).set(drivername="postgresql")
    owner_store = PgVectorStore(
        owner_url.render_as_string(hide_password=False), min_size=1, max_size=1
    )
    with pytest.raises(RuntimeError, match="runtime database role must be a non-owner"):
        await owner_store._get_pool()
    await owner_store.close()
    runtime_url = make_url(runtime_database_url).set(drivername="postgresql")
    runtime_store = PgVectorStore(
        runtime_url.render_as_string(hide_password=False), min_size=1, max_size=1
    )
    try:
        pool = await runtime_store._get_pool()
        async with pool.acquire() as connection:
            assert (
                await connection.fetchval("SELECT current_user")
                == make_url(runtime_database_url).username
            )
    finally:
        await runtime_store.close()


@pytest.mark.asyncio
async def test_retained_system_vector_pool_cannot_be_reused_in_a_request(monkeypatch, database_url):
    from backend.workers.system_vectors import SystemVectorStore

    owner_url = make_url(database_url).set(drivername="postgresql")
    store = SystemVectorStore(
        owner_url.render_as_string(hide_password=False), min_size=1, max_size=1
    )
    access_context._mode.set(None)
    access_context.mark_worker_process()
    try:
        with access_context.scheduler_access_scope():
            pool = await store._get_pool()
            async with pool.acquire() as connection:
                assert await connection.fetchval("SELECT 1") == 1
            with request_principal_scope():
                with pytest.raises(RuntimeError, match="explicit system worker scope"):
                    await store._get_pool()
                # Keeping the raw pool reference must not bypass its checkout guard.
                with pytest.raises(RuntimeError, match="explicit system worker scope"):
                    async with pool.acquire():
                        pytest.fail("request acquired a privileged vector connection")
    finally:
        await store.close()


def test_system_engine_rejects_retained_references_in_requests(monkeypatch, database_url):
    monkeypatch.setattr(system_database, "owner_database_url", lambda: database_url)
    monkeypatch.setattr(access_context, "_worker_pid", None)
    access_context._mode.set(None)
    with pytest.raises(RuntimeError, match="explicit system worker scope"):
        system_database.create_system_engine(pool_size=1, max_overflow=0)
    access_context.mark_worker_process()
    with access_context.scheduler_access_scope():
        engine = system_database.create_system_engine(pool_size=1, max_overflow=0)
        try:
            with engine.connect() as connection:
                assert connection.scalar(text("SELECT count(*) FROM access_tuples")) == 0
            with (
                request_principal_scope(),
                pytest.raises(RuntimeError, match="explicit system worker scope"),
            ):
                with engine.connect():
                    pytest.fail("request checked out a system connection")
            with engine.connect() as connection:
                assert connection.scalar(text("SELECT 1")) == 1
        finally:
            engine.dispose()


def test_system_factory_rejects_a_non_owner_runtime_role(monkeypatch, database_url):
    runtime = make_url(database_url).update_query_dict({"options": f"-c role={RUNTIME_ROLE}"})
    monkeypatch.setattr(
        system_database, "owner_database_url", lambda: runtime.render_as_string(hide_password=False)
    )
    access_context._mode.set(None)
    access_context.mark_worker_process()
    with access_context.scheduler_access_scope():
        engine = system_database.create_system_engine(pool_size=1, max_overflow=0)
        try:
            with pytest.raises(RuntimeError, match="cannot bypass governed table"):
                with engine.connect():
                    pytest.fail("runtime role entered the system pool")
        finally:
            engine.dispose()


def test_system_factory_uses_configured_owner_without_exposing_it_to_requests(
    monkeypatch, database_url, runtime_database_url
):
    from backend.config import settings

    monkeypatch.setattr(settings, "database_url", runtime_database_url)
    monkeypatch.setattr(settings, "database_migration_url", database_url)
    monkeypatch.setattr(access_context, "_worker_pid", None)
    previous_mode = access_context._mode.set(None)
    try:
        access_context.mark_worker_process()
        with access_context.scheduler_access_scope():
            engine = system_database.create_system_engine(pool_size=1, max_overflow=0)
            try:
                with engine.connect() as connection:
                    assert connection.scalar(text("SELECT 1")) == 1
                with (
                    request_principal_scope(),
                    pytest.raises(RuntimeError, match="explicit system worker scope"),
                ):
                    with engine.connect():
                        pytest.fail("request checked out a system connection")
            finally:
                engine.dispose()
    finally:
        access_context._mode.reset(previous_mode)
