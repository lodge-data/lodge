"""Actual archive cleanup retains references and recovers after storage deletion crashes."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.tables.storage.archive import archive_to_parquet
from backend.models.tables.data_tables import DataTable
from backend.modules.object_storage.factory import get_object_storage
from backend.modules.object_storage.tenant_scoped import project_storage_scope
from backend.modules.permissions.data_access import work
from backend.modules.permissions.data_access.governance_rules import Progress
from backend.modules.permissions.data_access.table_storage_cleanup import (
    ReferencesIncomplete,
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

pytestmark = pytest.mark.integration


def _archives(w, session):
    table = session.get(DataTable, w.table_id)
    first = archive_to_parquet(session, table.id)
    session.commit()
    second = archive_to_parquet(session, table.id)
    session.commit()
    job = session.scalar(
        text(
            "SELECT id FROM access_work WHERE project_id=:p AND kind='storage_cleanup' "
            "AND status='queued' ORDER BY created_at LIMIT 1"
        ),
        {"p": w.f.project},
    )
    assert job is not None
    item = next(item for item in work.claim(session, 1000) if item.id == job)
    session.commit()
    return first.key, second.key, item


def _progress(session, item):
    return Progress(
        lambda n: work.heartbeat(session, item, processed=n, cursor=None),
        session.commit,
        lambda: work.publication_fence(session, item),
        item.requested_by,
    )


def test_worker_deletes_only_unused_archive_and_keeps_live_snapshot(world, monkeypatch):
    w = world
    with system(monkeypatch), Session(w.owner_engine) as session:
        old, current, item = _archives(w, session)
        result = run_table_storage_cleanup(session, item, _progress(session, item))
        assert result == {"deleted": 1, "retained": 0}
        with project_storage_scope(w.f.tenant, w.f.project):
            storage = get_object_storage()
            assert not storage.exists(old)
            assert storage.exists(current)
        assert (
            session.scalar(
                text(
                    "SELECT state FROM lodge_private.table_storage_objects "
                    "WHERE project_id=:p AND object_key=:key"
                ),
                {"p": w.f.project, "key": old},
            )
            == "deleted"
        )


def test_committed_copy_before_cleanup_is_retained(world, monkeypatch):
    w = world
    with system(monkeypatch), Session(w.owner_engine) as session:
        old, _current, item = _archives(w, session)
        copy = DataTable(
            tenant_id=w.f.tenant,
            project_id=w.f.project,
            display_name="Copy",
            columns=[],
            pg_table_name=f"data_{w.f.project.hex[:8]}_{uuid.uuid4().hex[:8]}",
            storage_format="native",
            archived_parquet_key=old,
        )
        session.add(copy)
        session.commit()
        result = run_table_storage_cleanup(session, item, _progress(session, item))
        assert result == {"deleted": 0, "retained": 1}
        with project_storage_scope(w.f.tenant, w.f.project):
            assert get_object_storage().exists(old)


def test_crash_after_external_delete_leaves_tombstone_and_retry_completes(world, monkeypatch):
    w = world
    with system(monkeypatch), Session(w.owner_engine) as session:
        old, _current, item = _archives(w, session)
        with project_storage_scope(w.f.tenant, w.f.project):
            storage = get_object_storage()
        actual_delete = storage.delete

        def failed(key):
            actual_delete(key)
            raise RuntimeError("interrupted after storage delete")

        monkeypatch.setattr(storage, "delete", failed)
        with pytest.raises(RuntimeError, match="interrupted"):
            run_table_storage_cleanup(session, item, _progress(session, item))
        session.rollback()
        assert (
            session.scalar(
                text(
                    "SELECT state FROM lodge_private.table_storage_objects "
                    "WHERE project_id=:p AND object_key=:key"
                ),
                {"p": w.f.project, "key": old},
            )
            == "deleting"
        )
        copy = DataTable(
            tenant_id=w.f.tenant,
            project_id=w.f.project,
            display_name="Late copy",
            columns=[],
            pg_table_name=f"data_{w.f.project.hex[:8]}_{uuid.uuid4().hex[:8]}",
            storage_format="native",
            archived_parquet_key=old,
        )
        with pytest.raises(DBAPIError), session.begin_nested():
            session.add(copy)
            session.flush()
        session.rollback()
        monkeypatch.setattr(storage, "delete", actual_delete)
        session.execute(
            text("UPDATE access_work SET lease_until=now()-interval '1 second' WHERE id=:id"),
            {"id": item.id},
        )
        session.commit()
        retry = next(job for job in work.claim(session, 1000) if job.id == item.id)
        session.commit()
        assert retry.attempts > item.attempts
        assert run_table_storage_cleanup(session, retry, _progress(session, retry)) == {
            "deleted": 1,
            "retained": 0,
        }


def test_cleanup_refuses_while_existing_references_are_uncaptured(world, monkeypatch):
    """A row not yet captured would make the bytes it uses look unreferenced."""

    w = world
    with system(monkeypatch), Session(w.owner_engine) as session:
        old, current, item = _archives(w, session)
        session.execute(
            text("UPDATE lodge_private.table_storage_backfill_state SET complete=false")
        )
        session.commit()
        try:
            with pytest.raises(ReferencesIncomplete):
                run_table_storage_cleanup(session, item, _progress(session, item))
            session.rollback()
            with project_storage_scope(w.f.tenant, w.f.project):
                storage = get_object_storage()
                assert storage.exists(old)
                assert storage.exists(current)
        finally:
            session.execute(
                text("UPDATE lodge_private.table_storage_backfill_state SET complete=true")
            )
            session.commit()
