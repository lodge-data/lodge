"""Unit tests for the datatable snapshot recorder."""

from __future__ import annotations

import uuid
from datetime import date, datetime, timezone

import pandas as pd
import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.security.sql_safety import build_data_table_name
from backend.core.tables.ingestion.core import create_table_from_dataframe
from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import STORAGE_FORMAT_NATIVE, DataTable
from backend.modules.assets import AssetKind
from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.modules.versions import (
    DatatableSnapshotError,
    build_datatable_snapshot,
    latest_version,
    snapshot_datatable,
)
from backend.modules.versions.snapshots.datatable import (
    DEFAULT_SAMPLE_LIMIT,
    MAX_SAMPLE_LIMIT,
    _coerce_row,
)
from backend.tests.support.owner_privileges import schema_owner

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _canonical_storage(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    storage = LocalFilesystemBackend(tmp_path / "canonical")
    monkeypatch.setattr("backend.core.tables.storage.parquet._get_backend", lambda: storage)
    monkeypatch.setattr(
        "backend.core.tables.ingestion.core.resolve_new_table_storage_format",
        lambda: STORAGE_FORMAT_NATIVE,
    )


def _make_pg_table(session: Session, pg_name: str, rows: list[dict]) -> None:
    """Create a tiny pg table the snapshot builder can read from.

    Uses text DDL since this test module controls the name and
    already validates it matches the allowlist regex.
    """
    from backend.core.security.sql_safety import PG_IDENT_RE

    assert PG_IDENT_RE.fullmatch(pg_name), f"unsafe pg_name in test: {pg_name}"
    with schema_owner(session):
        session.execute(
            text(f'CREATE TABLE "{pg_name}" (id INTEGER, name TEXT, created TIMESTAMPTZ)')
        )
    for r in rows:
        session.execute(
            text(f'INSERT INTO "{pg_name}" (id, name, created) VALUES (:id, :name, :created)'),
            r,
        )
    session.commit()


def _seed_datatable(
    session: Session,
    project: Project,
    *,
    pg_name: str,
    columns: list[dict],
    row_count: int,
) -> DataTable:
    dt = DataTable(
        id=uuid.uuid4(),
        project_id=project.id,
        display_name="Test",
        pg_table_name=pg_name,
        columns=columns,
        row_count=row_count,
        storage_format="postgres",
        source_filename="test.csv",
    )
    session.add(dt)
    session.commit()
    session.refresh(dt)
    return dt


class TestCoerceRow:
    def test_passes_through_primitives(self) -> None:
        assert _coerce_row({"a": 1, "b": "x", "c": 1.5, "d": True, "e": None}) == {
            "a": 1,
            "b": "x",
            "c": 1.5,
            "d": True,
            "e": None,
        }

    def test_datetime_to_iso(self) -> None:
        dt = datetime(2026, 1, 1, 12, tzinfo=timezone.utc)
        assert _coerce_row({"t": dt})["t"].startswith("2026-01-01T12:00")

    def test_date_to_iso(self) -> None:
        assert _coerce_row({"d": date(2026, 1, 1)})["d"] == "2026-01-01"

    def test_decimal_to_string(self) -> None:
        from decimal import Decimal

        assert _coerce_row({"v": Decimal("1.234")}) == {"v": "1.234"}

    def test_uuid_to_string(self) -> None:
        u = uuid.uuid4()
        assert _coerce_row({"id": u}) == {"id": str(u)}

    def test_bytes_stringified_with_length(self) -> None:
        row = _coerce_row({"blob": b"hello"})
        assert row["blob"] == "<bytes:5>"

    def test_jsonb_dict_passthrough(self) -> None:
        assert _coerce_row({"meta": {"k": "v"}}) == {"meta": {"k": "v"}}


class TestBuildDatatableSnapshot:
    def test_captures_metadata_and_rows(self, db_session: Session, admin_user: User) -> None:
        project = Project(id=uuid.uuid4(), name="Snap", owner_id=admin_user.id)
        db_session.add(project)
        db_session.commit()

        dt = create_table_from_dataframe(
            db_session,
            project.id,
            "rows",
            pd.DataFrame([
                {"id": 1, "name": "alpha", "created": datetime(2026, 1, 1, tzinfo=timezone.utc)},
                {"id": 2, "name": "beta", "created": datetime(2026, 1, 2, tzinfo=timezone.utc)},
            ]),
            source_filename="test.csv",
        )

        snap = build_datatable_snapshot(db_session, dt)
        assert snap["display_name"] == "rows"
        assert snap["pg_table_name"] == dt.pg_table_name
        assert snap["row_count"] == 2
        assert snap["columns"][0]["name"] == "id"
        assert len(snap["sample_rows"]) == 2
        assert snap["sample_rows"][0]["name"] == "alpha"
        # datetime coerced to ISO string so the snapshot is
        # JSON-serializable (required by create_version's
        # fail-fast check).
        assert "2026-01-01" in snap["sample_rows"][0]["created"]
        assert snap["sample_truncated"] is False

    def test_truncation_flag_set_when_rows_exceed_limit(
        self, db_session: Session, admin_user: User
    ) -> None:
        project = Project(id=uuid.uuid4(), name="Trunc", owner_id=admin_user.id)
        db_session.add(project)
        db_session.commit()

        rows = [
            {"id": i, "name": f"n{i}", "created": datetime(2026, 1, 1, tzinfo=timezone.utc)}
            for i in range(5)
        ]
        dt = create_table_from_dataframe(
            db_session,
            project.id,
            "trunc",
            pd.DataFrame(rows),
            source_filename="test.csv",
        )

        snap = build_datatable_snapshot(db_session, dt, sample_limit=3)
        assert len(snap["sample_rows"]) == 3
        assert snap["sample_truncated"] is True

    def test_unsafe_pg_table_name_rejected(self, db_session: Session, admin_user: User) -> None:
        project = Project(id=uuid.uuid4(), name="Unsafe", owner_id=admin_user.id)
        db_session.add(project)
        db_session.commit()

        # Bypass the normal allowlist by hand-crafting a row with a
        # bad pg_table_name. The snapshot builder MUST refuse —
        # otherwise a hand-edited row becomes a SQL-injection vector
        # through the SELECT * from pg_name.
        dt = _seed_datatable(
            db_session,
            project,
            pg_name="naughty; DROP TABLE users",
            columns=[],
            row_count=0,
        )
        with pytest.raises(DatatableSnapshotError, match="unsafe"):
            build_datatable_snapshot(db_session, dt)

    def test_missing_pg_table_does_not_crash(self, db_session: Session, admin_user: User) -> None:
        # Operator drops the pg table out from under the DataTable
        # row; snapshot builder should capture metadata + empty
        # sample_rows rather than raising.
        project = Project(id=uuid.uuid4(), name="Drop", owner_id=admin_user.id)
        db_session.add(project)
        db_session.commit()

        dt = _seed_datatable(
            db_session,
            project,
            pg_name=build_data_table_name(project.id, "gone"),
            columns=[{"name": "id", "type": "INTEGER"}],
            row_count=0,
        )
        snap = build_datatable_snapshot(db_session, dt)
        assert snap["sample_rows"] == []
        assert snap["row_count"] == 0


class TestSampleLimitBounds:
    def test_clamps_to_max(self, db_session: Session, admin_user: User) -> None:
        project = Project(id=uuid.uuid4(), name="Clamp", owner_id=admin_user.id)
        db_session.add(project)
        db_session.commit()
        dt = _seed_datatable(
            db_session,
            project,
            pg_name=build_data_table_name(project.id, "clamp"),
            columns=[],
            row_count=0,
        )
        # pg table missing → sample empty; confirm the clamp
        # logic didn't error on the absurd limit.
        snap = build_datatable_snapshot(db_session, dt, sample_limit=MAX_SAMPLE_LIMIT * 100)
        assert snap["sample_limit"] == MAX_SAMPLE_LIMIT

    def test_clamps_to_min(self, db_session: Session, admin_user: User) -> None:
        project = Project(id=uuid.uuid4(), name="Min", owner_id=admin_user.id)
        db_session.add(project)
        db_session.commit()
        dt = _seed_datatable(
            db_session,
            project,
            pg_name=build_data_table_name(project.id, "min"),
            columns=[],
            row_count=0,
        )
        snap = build_datatable_snapshot(db_session, dt, sample_limit=0)
        assert snap["sample_limit"] == 1


class TestSnapshotDatatable:
    def test_creates_asset_version(self, db_session: Session, admin_user: User) -> None:
        project = Project(id=uuid.uuid4(), name="End2End", owner_id=admin_user.id)
        db_session.add(project)
        db_session.commit()

        pg_name = build_data_table_name(project.id, "e2e")
        _make_pg_table(
            db_session,
            pg_name,
            [{"id": 1, "name": "one", "created": datetime(2026, 1, 1, tzinfo=timezone.utc)}],
        )
        dt = _seed_datatable(
            db_session,
            project,
            pg_name=pg_name,
            columns=[{"name": "id", "type": "INTEGER"}],
            row_count=1,
        )

        version = snapshot_datatable(db_session, dt.id, label="start", actor_id=admin_user.id)
        db_session.commit()
        assert version.version_number == 1
        assert version.asset_kind == AssetKind.DATATABLE.value
        assert version.asset_id == dt.id
        assert version.label == "start"
        assert version.created_by == admin_user.id
        assert version.snapshot["row_count"] == 1

        # Sequential snapshots increment the version number.
        v2 = snapshot_datatable(db_session, dt.id)
        db_session.commit()
        assert v2.version_number == 2
        assert latest_version(db_session, AssetKind.DATATABLE, dt.id).version_number == 2

    def test_missing_datatable_raises(self, db_session: Session) -> None:
        with pytest.raises(DatatableSnapshotError, match="not found"):
            snapshot_datatable(db_session, uuid.uuid4())


class TestDefaultSampleLimit:
    def test_default_limit_is_reasonable(self) -> None:
        # Guard against a surprise change to the default cap. The
        # history UI + diff helpers assume this is ≤ 10k so a
        # client reading one snapshot doesn't pull down MB of
        # row data.
        assert 100 <= DEFAULT_SAMPLE_LIMIT <= 10_000
