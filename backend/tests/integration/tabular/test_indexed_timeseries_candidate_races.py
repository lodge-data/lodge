"""Policy and data changes cannot outrun the indexed candidate guard."""

import time
from concurrent.futures import ThreadPoolExecutor
from queue import Queue
from types import SimpleNamespace

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.tests.integration.tabular.test_indexed_timeseries_candidates import (
    _candidates,
    _prepare,
    _visible,
)
from backend.tests.support.data_access import access_fixture as access_fixture

pytestmark = pytest.mark.integration


def _wait_for_source_lock(owner_engine, pid):
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        with owner_engine.connect() as observer:
            waiting = observer.scalar(
                text(
                    "SELECT EXISTS(SELECT 1 FROM pg_locks WHERE pid=:pid "
                    "AND relation='public.entity_timeseries_source_refs'::regclass "
                    "AND NOT granted)"
                ),
                {"pid": pid},
            )
        if waiting:
            return
        time.sleep(0.02)
    pytest.fail("candidate read did not wait for the source lock")


def test_probe_holds_policy_relations_against_concurrent_ddl(
    engine, owner_engine, access_fixture, monkeypatch
):
    from sqlalchemy.exc import OperationalError

    fixture = access_fixture
    project = SimpleNamespace(id=fixture.project, tenant_id=fixture.tenant)
    with Session(owner_engine) as session:
        _prepare(session, project, monkeypatch)
    with (
        tenant_scope(fixture.tenant),
        principal_scope(fixture.principal),
        Session(engine) as session,
    ):
        assert _candidates(session, project, ["selected"])[0] == {True}
        locked = set(
            session.execute(
                text(
                    "SELECT relation::regclass::text FROM pg_locks "
                    "WHERE pid=pg_backend_pid() AND mode='AccessShareLock' AND granted "
                    "AND relation IN ('public.entity_timeseries_cache'::regclass, "
                    "'public.entity_timeseries_source_refs'::regclass, "
                    "'public.principal_visible_tuples'::regclass, 'public.projects'::regclass)"
                )
            ).scalars()
        )
        assert locked == {
            "entity_timeseries_cache",
            "entity_timeseries_source_refs",
            "principal_visible_tuples",
            "projects",
        }
        with pytest.raises(OperationalError) as error:
            with owner_engine.begin() as connection:
                connection.execute(text("SET LOCAL lock_timeout='100ms'"))
                connection.execute(
                    text(
                        "CREATE POLICY indexed_probe_race ON entity_timeseries_source_refs "
                        "AS RESTRICTIVE FOR SELECT USING (false)"
                    )
                )
        assert error.value.orig.pgcode == "55P03"


def test_probe_fails_closed_when_policy_changes_after_transaction_snapshot(
    engine, owner_engine, access_fixture, monkeypatch
):
    fixture = access_fixture
    project = SimpleNamespace(id=fixture.project, tenant_id=fixture.tenant)
    with Session(owner_engine) as session:
        _prepare(session, project, monkeypatch)
    try:
        with (
            tenant_scope(fixture.tenant),
            principal_scope(fixture.principal),
            Session(engine.execution_options(isolation_level="REPEATABLE READ")) as session,
        ):
            session.execute(text("SELECT count(*) FROM pg_policies")).scalar_one()
            with owner_engine.begin() as connection:
                connection.execute(
                    text(
                        "CREATE POLICY indexed_probe_snapshot_deny "
                        "ON entity_timeseries_source_refs "
                        "AS RESTRICTIVE FOR SELECT USING (false)"
                    )
                )
            usable, candidates = _candidates(session, project, ["selected"])
            visible = _visible(session, project, ["selected"])
            assert usable == {False}
            assert not candidates.difference(visible)
    finally:
        with owner_engine.begin() as connection:
            connection.execute(
                text(
                    "DROP POLICY IF EXISTS indexed_probe_snapshot_deny "
                    "ON entity_timeseries_source_refs"
                )
            )


def test_probe_rechecks_policy_after_waiting_on_concurrent_ddl(
    engine, owner_engine, access_fixture, monkeypatch
):
    fixture = access_fixture
    project = SimpleNamespace(id=fixture.project, tenant_id=fixture.tenant)
    with Session(owner_engine) as session:
        _prepare(session, project, monkeypatch)
    pids = Queue()

    def read_during_ddl():
        with (
            tenant_scope(fixture.tenant),
            principal_scope(fixture.principal),
            Session(engine) as session,
        ):
            pids.put(session.scalar(text("SELECT pg_backend_pid()")))
            result = _candidates(session, project, ["selected"])
            return result, _visible(session, project, ["selected"])

    pool = ThreadPoolExecutor(max_workers=1)
    try:
        with owner_engine.connect() as connection:
            transaction = connection.begin()
            try:
                connection.execute(
                    text(
                        "CREATE POLICY indexed_probe_concurrent_deny "
                        "ON entity_timeseries_source_refs "
                        "AS RESTRICTIVE FOR SELECT USING (false)"
                    )
                )
                future = pool.submit(read_during_ddl)
                pid = pids.get(timeout=10)
                _wait_for_source_lock(owner_engine, pid)
                transaction.commit()
            finally:
                if transaction.is_active:
                    transaction.rollback()
        result, visible = future.result(timeout=15)
        assert result == ({False}, set())
        assert visible == set()
    finally:
        pool.shutdown(wait=True)
        with owner_engine.begin() as connection:
            connection.execute(
                text(
                    "DROP POLICY IF EXISTS indexed_probe_concurrent_deny "
                    "ON entity_timeseries_source_refs"
                )
            )


def test_indexed_read_keeps_its_statement_snapshot_when_values_change(
    engine, owner_engine, access_fixture, monkeypatch
):
    fixture = access_fixture
    project = SimpleNamespace(id=fixture.project, tenant_id=fixture.tenant)
    with Session(owner_engine) as session:
        source_id, _ = _prepare(session, project, monkeypatch)
    pids = Queue()

    def read_during_update():
        with (
            tenant_scope(fixture.tenant),
            principal_scope(fixture.principal),
            Session(engine) as session,
        ):
            pids.put(session.scalar(text("SELECT pg_backend_pid()")))
            result = _candidates(session, project, ["selected"])
            return result, _visible(session, project, ["selected"])

    pool = ThreadPoolExecutor(max_workers=1)
    try:
        with owner_engine.connect() as connection:
            transaction = connection.begin()
            try:
                connection.execute(
                    text("LOCK TABLE entity_timeseries_source_refs IN ACCESS EXCLUSIVE MODE")
                )
                future = pool.submit(read_during_update)
                _wait_for_source_lock(owner_engine, pids.get(timeout=10))
                connection.execute(
                    text(
                        "UPDATE entity_timeseries_cache SET value_string=ARRAY['changed'] "
                        "WHERE source_ref_id=:source"
                    ),
                    {"source": source_id},
                )
                transaction.commit()
            finally:
                if transaction.is_active:
                    transaction.rollback()
        result, visible_after = future.result(timeout=15)
        assert result == ({True}, {source_id})
        assert visible_after == set()
    finally:
        pool.shutdown(wait=True)
