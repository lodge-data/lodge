"""Tests for the datatable parquet archive.

Pins:

- ``archive_to_parquet`` reads every row of the live backing
  table, writes a parquet blob to the configured object-storage
  backend, and stamps ``DataTable.archived_parquet_key`` on the
  row.
- The blob key follows ``datatables/{project_id}/{datatable_id}/archives/{snapshot_id}.parquet``
  — UUID-only segments, no operator-controllable text. The
  cleanup path on project-delete relies on this shape.
- ``read_parquet_archive`` is the read-side primitive — round-trip
  byte-for-byte through pandas.
- Errors PROPAGATE (unlike document-blob ingestion). The caller (admin
  endpoint) translates failure into an actionable HTTP error so
  the operator does NOT delete the live table thinking the
  archive succeeded.
- Defense-in-depth: a tampered ``pg_table_name`` is rejected
  before any identifier interpolation reaches SQL.
"""

from __future__ import annotations

import uuid

import pandas as pd
import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.security.sql_safety import PG_IDENT_RE
from backend.core.tables.ingestion.core import create_table_from_dataframe
from backend.core.tables.storage.archive import (
    ArchiveResult,
    DataTableArchiveError,
    _build_parquet_key,
    archive_to_parquet,
    read_parquet_archive,
)
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import STORAGE_FORMAT_NATIVE, DataTable
from backend.modules.object_storage.local import LocalFilesystemBackend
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


def _seed_live_table(session: Session, project: Project, rows: list[dict]) -> DataTable:
    return create_table_from_dataframe(
        session,
        project.id,
        "Test",
        pd.DataFrame(rows, columns=["id", "name"]),
        source_filename="test.csv",
    )


def _make_pg_table(session: Session, pg_name: str, rows: list[dict]) -> None:
    assert PG_IDENT_RE.fullmatch(pg_name), f"unsafe pg_name in test: {pg_name}"
    with schema_owner(session):
        session.execute(text(f'CREATE TABLE "{pg_name}" (id INTEGER, name TEXT)'))
    for r in rows:
        session.execute(
            text(f'INSERT INTO "{pg_name}" (id, name) VALUES (:id, :name)'),
            r,
        )
    session.commit()


def _seed_datatable(
    session: Session,
    project: Project,
    *,
    pg_name: str,
    row_count: int = 0,
) -> DataTable:
    dt = DataTable(
        id=uuid.uuid4(),
        project_id=project.id,
        display_name="Test",
        pg_table_name=pg_name,
        columns=[{"name": "id", "type": "INTEGER"}, {"name": "name", "type": "TEXT"}],
        row_count=row_count,
        storage_format="postgres",
        source_filename="test.csv",
    )
    session.add(dt)
    session.commit()
    session.refresh(dt)
    return dt


def _patch_backend(monkeypatch, backend) -> None:
    """The archive and transaction paths share the parquet backend."""
    from backend.core.tables.storage import parquet

    monkeypatch.setattr(parquet, "_get_backend", lambda: backend)


class TestArchiveRoundTrip:
    def test_archive_writes_parquet_and_stamps_key(
        self,
        db_session: Session,
        project: Project,
        tmp_path,
        monkeypatch,
    ) -> None:
        """Happy path — canonical rows go in, parquet bytes land
        at a fresh immutable key, the row carries the key
        afterwards, and the read-side primitive returns a
        DataFrame whose values match the seed rows."""
        backend = LocalFilesystemBackend(tmp_path)
        _patch_backend(monkeypatch, backend)

        dt = _seed_live_table(
            db_session,
            project,
            [{"id": 1, "name": "alpha"}, {"id": 2, "name": "beta"}],
        )

        result = archive_to_parquet(db_session, dt.id)
        db_session.commit()
        db_session.refresh(dt)

        expected_key = result.key
        assert expected_key.startswith(f"datatables/{project.id}/{dt.id}/archives/")
        assert isinstance(result, ArchiveResult)
        assert result.key == expected_key
        assert result.row_count == 2
        assert dt.archived_parquet_key == expected_key
        assert backend.exists(expected_key)

        df = read_parquet_archive(dt)
        assert len(df) == 2
        assert sorted(df["id"].tolist()) == [1, 2]
        assert sorted(df["name"].tolist()) == ["alpha", "beta"]

    def test_archive_empty_table_succeeds(
        self,
        db_session: Session,
        project: Project,
        tmp_path,
        monkeypatch,
    ) -> None:
        """A table with zero rows is a legitimate archive target —
        operators may want a zero-row checkpoint before deleting
        an empty placeholder table. The parquet blob exists, the
        DataFrame is empty, and the round-trip works."""
        backend = LocalFilesystemBackend(tmp_path)
        _patch_backend(monkeypatch, backend)

        dt = _seed_live_table(db_session, project, [])

        result = archive_to_parquet(db_session, dt.id)
        db_session.commit()
        assert backend.exists(result.key)
        assert result.row_count == 0
        # An empty pandas DataFrame has no columns — pyarrow encodes
        # an empty schema; reading it back yields the same.
        df = read_parquet_archive(dt)
        assert len(df) == 0


class TestKeyShape:
    def test_key_format_uses_project_and_table_uuids(self) -> None:
        """Archives live inside the table namespace and never overwrite history."""
        project_id = uuid.uuid4()
        table_id = uuid.uuid4()
        key = _build_parquet_key(project_id, table_id)
        prefix = f"datatables/{project_id}/{table_id}/archives/"
        assert key.startswith(prefix)
        uuid.UUID(key.removeprefix(prefix).removesuffix(".parquet"))
        assert _build_parquet_key(project_id, table_id) != key


class TestErrorsPropagate:
    """Distinct from the best-effort document blob path. The
    archive helper is called from an explicit operator endpoint;
    a silent failure would let the operator delete the live table
    believing the cold-storage snapshot exists."""

    def test_missing_datatable_raises(
        self,
        db_session: Session,
    ) -> None:
        with pytest.raises(DataTableArchiveError, match="not found"):
            archive_to_parquet(db_session, uuid.uuid4())

    def test_tampered_pg_table_name_rejected(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        """Defense-in-depth — if a row's ``pg_table_name`` has been
        mutated post-create (direct psql, broken migration), the
        archive helper refuses BEFORE interpolating into SQL.
        Failing-closed beats SELECT-injection on the live table."""
        # Bypass the model's max_length validation by using a
        # name that's the right length but fails the strict
        # allowlist regex.
        dt = DataTable(
            id=uuid.uuid4(),
            project_id=project.id,
            display_name="Tampered",
            pg_table_name="not_a_valid_data_table_name",  # missing data_<8hex>_ prefix
            columns=[],
            row_count=0,
            source_filename="t.csv",
        )
        db_session.add(dt)
        db_session.commit()

        with pytest.raises(DataTableArchiveError, match="allowlist"):
            archive_to_parquet(db_session, dt.id)

    def test_backend_put_failure_propagates(
        self,
        db_session: Session,
        project: Project,
        tmp_path,
        monkeypatch,
    ) -> None:
        """A failed put MUST raise. Best-effort here would let an
        operator delete the live table thinking the snapshot
        exists. The row's ``archived_parquet_key`` stays NULL so
        a retry can land cleanly. The user-facing message must NOT
        embed raw exception text from the backend (would leak
        bucket/region/endpoint config to the HTTP response)."""

        class _FailingBackend(LocalFilesystemBackend):
            def put(self, key, data, *, content_type=None):  # type: ignore[override]
                raise RuntimeError("s3://leaky-bucket-name/region/probe")

        dt = _seed_live_table(db_session, project, [{"id": 1, "name": "alpha"}])
        backend = _FailingBackend(tmp_path / "canonical")
        _patch_backend(monkeypatch, backend)

        with pytest.raises(DataTableArchiveError) as excinfo:
            archive_to_parquet(db_session, dt.id)
        # Generic message — raw backend error stays in the chained
        # cause for server-side log inspection only.
        assert "Parquet put failed" in str(excinfo.value)
        assert "leaky-bucket-name" not in str(excinfo.value)
        assert excinfo.value.__cause__ is not None
        db_session.refresh(dt)
        assert dt.archived_parquet_key is None

    def test_backend_unavailable_propagates(
        self,
        db_session: Session,
        project: Project,
        monkeypatch,
    ) -> None:
        """If ``get_object_storage()`` itself raises (misconfigured
        deployment, missing optional dep), the helper translates
        to ``DataTableArchiveError`` rather than letting an opaque
        ImportError / RuntimeError bubble through the endpoint.
        Raw cause stays out of the user-facing message."""
        from backend.core.tables.storage import parquet

        dt = _seed_live_table(db_session, project, [{"id": 1, "name": "alpha"}])

        def _broken(*_args, **_kwargs):
            raise parquet.ParquetIOError("backend unavailable") from RuntimeError(
                "AWS_SECRET_ACCESS_KEY=leaky"
            )

        monkeypatch.setattr(parquet, "put_parquet_file", _broken)

        with pytest.raises(DataTableArchiveError) as excinfo:
            archive_to_parquet(db_session, dt.id)
        assert "backend unavailable" in str(excinfo.value)
        assert "AWS_SECRET" not in str(excinfo.value)


class TestReadArchive:
    def test_read_without_key_raises(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        """A row that's never been archived has ``archived_parquet_key=None``;
        the read primitive must refuse rather than silently
        return an empty DataFrame (which would mask a data-loss
        scenario where the operator THINKS they've archived)."""
        pg_name = "data_abcd1234_no_key"
        _make_pg_table(db_session, pg_name, [])
        dt = _seed_datatable(db_session, project, pg_name=pg_name)
        with pytest.raises(DataTableArchiveError, match="no archived parquet"):
            read_parquet_archive(dt)

    def test_read_backend_failure_message_strips_raw_cause(
        self,
        db_session: Session,
        project: Project,
        tmp_path,
        monkeypatch,
    ) -> None:
        """Same defense as the write path: raw backend exception
        text never reaches the user-facing message."""
        backend = LocalFilesystemBackend(tmp_path)
        _patch_backend(monkeypatch, backend)
        pg_name = "data_abcd1234_no_blob_msg"
        _make_pg_table(db_session, pg_name, [])
        dt = _seed_datatable(db_session, project, pg_name=pg_name)
        secret = str(uuid.uuid4())
        dt.archived_parquet_key = f"datatables/{project.id}/{dt.id}/archives/{secret}.parquet"
        db_session.add(dt)
        db_session.commit()

        with pytest.raises(DataTableArchiveError) as excinfo:
            read_parquet_archive(dt)
        assert secret not in str(excinfo.value)

    def test_read_backend_failure_propagates(
        self,
        db_session: Session,
        project: Project,
        tmp_path,
        monkeypatch,
    ) -> None:
        """A read against a missing key (someone manually deleted
        the blob, or the backend is unreachable) must surface as
        ``DataTableArchiveError`` so the audit trail can capture
        the difference between "no archive" and "archive lost"."""
        backend = LocalFilesystemBackend(tmp_path)
        _patch_backend(monkeypatch, backend)

        # Stamp a key on the row but never write the blob.
        pg_name = "data_abcd1234_lost_blob"
        _make_pg_table(db_session, pg_name, [])
        dt = _seed_datatable(db_session, project, pg_name=pg_name)
        dt.archived_parquet_key = f"datatables/{project.id}/{dt.id}.parquet"
        db_session.add(dt)
        db_session.commit()

        with pytest.raises(DataTableArchiveError, match="parquet read failed"):
            read_parquet_archive(dt)
