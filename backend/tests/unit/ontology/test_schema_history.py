"""Tests for datatable schema snapshot model + helpers."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlmodel import Session, select

from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.schema_snapshots import DataTableSchemaSnapshot
from backend.modules.schema_history import (
    columns_equal,
    latest_snapshot,
    record_schema_snapshot,
    record_schema_snapshot_if_changed,
    snapshots_for_datatable,
)

pytestmark = pytest.mark.unit


def _table(session: Session, project: Project) -> DataTable:
    t = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="t",
        pg_table_name=f"t_{uuid.uuid4().hex[:6]}",
        columns=[{"name": "a", "type": "int"}],
        row_count=0,
    )
    session.add(t)
    session.commit()
    session.refresh(t)
    return t


class TestColumnsEqual:
    def test_order_preserving(self) -> None:
        a = [{"name": "a", "type": "int"}, {"name": "b", "type": "text"}]
        b = [{"name": "b", "type": "text"}, {"name": "a", "type": "int"}]
        # Reordering columns is a schema change from the user's POV.
        assert columns_equal(a, b) is False

    def test_ignores_extra_keys(self) -> None:
        a = [{"name": "x", "type": "int", "nullable": False}]
        b = [{"name": "x", "type": "int"}]
        assert columns_equal(a, b) is True

    def test_nulls_treated_as_empty(self) -> None:
        assert columns_equal(None, []) is True
        assert columns_equal([], None) is True


class TestRecordSchemaSnapshot:
    def test_inserts_row_with_normalized_columns(
        self, db_session: Session, project: Project
    ) -> None:
        t = _table(db_session, project)
        snap = record_schema_snapshot(
            db_session,
            datatable_id=t.id,
            tenant_id=project.tenant_id,
            columns=[
                {"name": "id", "type": "uuid", "nullable": False},
                {"name": "name", "type": "text"},
            ],
        )
        db_session.commit()

        stored = db_session.scalars(
            select(DataTableSchemaSnapshot).where(DataTableSchemaSnapshot.id == snap.id)
        ).one()
        # ``nullable`` key was dropped on normalization.
        assert stored.schema_snapshot == [
            {"name": "id", "type": "uuid"},
            {"name": "name", "type": "text"},
        ]

    def test_accepts_explicit_captured_at(self, db_session: Session, project: Project) -> None:
        t = _table(db_session, project)
        then = datetime.now(timezone.utc) - timedelta(days=3)
        snap = record_schema_snapshot(
            db_session,
            datatable_id=t.id,
            tenant_id=project.tenant_id,
            columns=[{"name": "x", "type": "int"}],
            captured_at=then,
        )
        db_session.commit()
        stored = snap.captured_at
        if stored.tzinfo is None:
            stored = stored.replace(tzinfo=timezone.utc)
        assert abs((stored - then).total_seconds()) < 1


class TestRecordIfChanged:
    def test_first_call_always_lands(self, db_session: Session, project: Project) -> None:
        t = _table(db_session, project)
        result = record_schema_snapshot_if_changed(
            db_session,
            datatable_id=t.id,
            tenant_id=project.tenant_id,
            columns=[{"name": "a", "type": "int"}],
        )
        db_session.commit()
        assert result is not None

    def test_no_change_is_noop(self, db_session: Session, project: Project) -> None:
        t = _table(db_session, project)
        record_schema_snapshot_if_changed(
            db_session,
            datatable_id=t.id,
            tenant_id=project.tenant_id,
            columns=[{"name": "a", "type": "int"}],
        )
        db_session.commit()
        result = record_schema_snapshot_if_changed(
            db_session,
            datatable_id=t.id,
            tenant_id=project.tenant_id,
            columns=[{"name": "a", "type": "int"}],
        )
        db_session.commit()
        assert result is None
        rows = snapshots_for_datatable(db_session, datatable_id=t.id, tenant_id=project.tenant_id)
        assert len(rows) == 1

    def test_schema_change_appends(self, db_session: Session, project: Project) -> None:
        t = _table(db_session, project)
        record_schema_snapshot_if_changed(
            db_session,
            datatable_id=t.id,
            tenant_id=project.tenant_id,
            columns=[{"name": "a", "type": "int"}],
        )
        db_session.commit()
        second = record_schema_snapshot_if_changed(
            db_session,
            datatable_id=t.id,
            tenant_id=project.tenant_id,
            columns=[{"name": "a", "type": "int"}, {"name": "b", "type": "text"}],
        )
        db_session.commit()
        assert second is not None
        rows = snapshots_for_datatable(db_session, datatable_id=t.id, tenant_id=project.tenant_id)
        assert len(rows) == 2
        # Newest-first.
        assert rows[0].schema_snapshot == [
            {"name": "a", "type": "int"},
            {"name": "b", "type": "text"},
        ]


class TestLatestAndList:
    def test_latest_returns_newest(self, db_session: Session, project: Project) -> None:
        t = _table(db_session, project)
        record_schema_snapshot(
            db_session,
            datatable_id=t.id,
            tenant_id=project.tenant_id,
            columns=[{"name": "a", "type": "int"}],
        )
        db_session.commit()
        newer = record_schema_snapshot(
            db_session,
            datatable_id=t.id,
            tenant_id=project.tenant_id,
            columns=[{"name": "b", "type": "text"}],
        )
        db_session.commit()
        latest = latest_snapshot(db_session, datatable_id=t.id, tenant_id=project.tenant_id)
        assert latest is not None
        assert latest.id == newer.id

    def test_latest_none_when_empty(self, db_session: Session, project: Project) -> None:
        t = _table(db_session, project)
        assert latest_snapshot(db_session, datatable_id=t.id, tenant_id=project.tenant_id) is None

    def test_cascade_on_datatable_delete(self, db_session: Session, project: Project) -> None:
        """ON DELETE CASCADE — dropping a datatable wipes its
        snapshots, which keeps the admin data catalog tidy."""
        t = _table(db_session, project)
        record_schema_snapshot(
            db_session,
            datatable_id=t.id,
            tenant_id=project.tenant_id,
            columns=[{"name": "a", "type": "int"}],
        )
        db_session.commit()

        db_session.delete(t)
        db_session.commit()

        rows = list(
            db_session.scalars(
                select(DataTableSchemaSnapshot).where(DataTableSchemaSnapshot.datatable_id == t.id)
            ).all()
        )
        assert rows == []

    def test_tenant_isolation(self, db_session: Session, project: Project) -> None:
        t = _table(db_session, project)
        tenant_a = project.tenant_id
        record_schema_snapshot(
            db_session,
            datatable_id=t.id,
            columns=[{"name": "a", "type": "int"}],
            tenant_id=tenant_a,
        )
        db_session.commit()
        assert latest_snapshot(db_session, datatable_id=t.id, tenant_id=None) is None
        assert latest_snapshot(db_session, datatable_id=t.id, tenant_id=tenant_a) is not None
