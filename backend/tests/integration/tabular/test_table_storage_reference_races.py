"""Two independent writers cannot publish a reference across deletion admission."""

import uuid
from concurrent.futures import ThreadPoolExecutor, TimeoutError
from contextvars import copy_context
from threading import Event

import pytest
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.models.tables.data_tables import DataTable
from backend.modules.permissions.data_access.table_storage_cleanup import (
    _claim_object,
    run_table_storage_cleanup,
)
from backend.tests.integration.tabular.test_table_row_rule_backfill import (
    access_fixture as access_fixture,
)
from backend.tests.integration.tabular.test_table_row_rule_backfill import (
    iceberg_catalog as iceberg_catalog,
)
from backend.tests.integration.tabular.test_table_row_rule_backfill import (
    native_storage as native_storage,
)
from backend.tests.integration.tabular.test_table_row_rule_backfill import (
    system,
)
from backend.tests.integration.tabular.test_table_row_rule_backfill import (
    world as world,
)
from backend.tests.integration.tabular.test_table_storage_cleanup import _archives, _progress

pytestmark = pytest.mark.integration


def _copy(w, key):
    return DataTable(
        tenant_id=w.f.tenant,
        project_id=w.f.project,
        display_name="Concurrent copy",
        pg_table_name=f"data_{w.f.project.hex[:8]}_{uuid.uuid4().hex[:8]}",
        columns=[],
        storage_format="native",
        archived_parquet_key=key,
    )


def test_copy_transaction_serializes_before_cleanup_claim(world, monkeypatch):
    w = world
    ready, release, deleting = Event(), Event(), Event()
    with system(monkeypatch), Session(w.owner_engine) as session, ThreadPoolExecutor(2) as pool:
        old, _current, item = _archives(w, session)

        def copy():
            with Session(w.owner_engine) as writer:
                writer.add(_copy(w, old))
                writer.flush()
                ready.set()
                assert release.wait(10)
                writer.commit()

        def cleanup():
            with Session(w.owner_engine) as worker:
                deleting.set()
                return run_table_storage_cleanup(worker, item, _progress(worker, item))

        copying = pool.submit(copy_context().run, copy)
        assert ready.wait(10)
        cleanup_run = pool.submit(copy_context().run, cleanup)
        assert deleting.wait(10)
        try:
            with pytest.raises(TimeoutError):
                cleanup_run.result(timeout=0.1)
        finally:
            release.set()
        copying.result(timeout=10)
        assert cleanup_run.result(timeout=10) == {"deleted": 0, "retained": 1}


def test_committed_deletion_claim_refuses_a_waiting_copy(world, monkeypatch):
    w = world
    started = Event()
    with system(monkeypatch), Session(w.owner_engine) as session, ThreadPoolExecutor(1) as pool:
        old, _current, item = _archives(w, session)
        assert _claim_object(session, w.f.project, old)["state"] == "deleting"

        def copy():
            with Session(w.owner_engine) as writer:
                started.set()
                writer.add(_copy(w, old))
                try:
                    writer.commit()
                except DBAPIError as exc:
                    writer.rollback()
                    return exc.orig.pgcode
                raise AssertionError("A deletion claim must fence the new reference")

        copying = pool.submit(copy_context().run, copy)
        assert started.wait(10)
        try:
            with pytest.raises(TimeoutError):
                copying.result(timeout=0.1)
        finally:
            session.commit()
        assert copying.result(timeout=10) == "55000"
        assert run_table_storage_cleanup(session, item, _progress(session, item)) == {
            "deleted": 1,
            "retained": 0,
        }
