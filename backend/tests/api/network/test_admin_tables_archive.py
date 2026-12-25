"""Integration tests for /api/admin/tables/{id}/archive-to-parquet."""

from __future__ import annotations

import uuid

import pandas as pd
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlmodel import Session

from backend.core.tables.ingestion.core import create_table_from_dataframe
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.tests.support.owner_privileges import schema_owner

pytestmark = pytest.mark.integration


def _seed_table(
    db_session: Session,
    project: Project,
    *,
    pg_name: str,
    rows: list[dict],
) -> DataTable:
    df = pd.DataFrame(rows, columns=["id", "name"])
    dt = create_table_from_dataframe(
        session=db_session,
        project_id=project.id,
        display_name="Probe",
        df=df,
        source_filename="probe.csv",
        physical_name_hint=pg_name,
    )
    db_session.commit()
    db_session.refresh(dt)
    return dt


def _patch_backend(monkeypatch, backend) -> None:
    import backend.modules.object_storage.factory as factory_mod

    monkeypatch.setattr(factory_mod, "get_object_storage", lambda: backend)


class TestArchiveEndpoint:
    def test_archive_succeeds_201_and_stamps_key(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        tmp_path,
        monkeypatch,
    ) -> None:
        from sqlalchemy import select as sa_select

        from backend.models.audit.logs import AuditLog
        from backend.modules.object_storage.local import LocalFilesystemBackend

        backend = LocalFilesystemBackend(tmp_path)
        _patch_backend(monkeypatch, backend)

        dt = _seed_table(
            db_session,
            project,
            pg_name="data_abcd1234_admin_rt",
            rows=[{"id": 1, "name": "alpha"}, {"id": 2, "name": "beta"}],
        )

        res = admin_client.post(f"/api/admin/tables/{dt.id}/archive-to-parquet")
        assert res.status_code == 201, res.text
        body = res.json()
        expected_key = body["archived_parquet_key"]
        assert expected_key.startswith(f"datatables/{project.id}/{dt.id}/archives/")
        assert body["archived_parquet_key"] == expected_key
        # Row count comes from the actual DataFrame written to
        # the blob, not the (potentially stale) DataTable.row_count
        # column.
        assert body["row_count"] == 2
        assert backend.exists(expected_key)

        # Row stamped on the model.
        db_session.expire_all()
        refreshed = db_session.get(DataTable, dt.id)
        assert refreshed is not None
        assert refreshed.archived_parquet_key == expected_key

        # Hash-chained audit event landed — institutional record
        # of the compliance declaration. Without this an archived
        # parquet blob has no SQL-queryable trail of who triggered
        # the snapshot or when.
        audit_rows = list(
            db_session.execute(
                sa_select(AuditLog).where(  # type: ignore[call-overload]
                    AuditLog.event_type == "datatable.archive",  # type: ignore[arg-type]
                    AuditLog.target_id == str(dt.id),  # type: ignore[arg-type]
                )
            ).scalars()
        )
        assert len(audit_rows) == 1
        assert audit_rows[0].outcome == "success"
        assert audit_rows[0].details["row_count"] == 2
        assert audit_rows[0].details["archived_parquet_key"] == expected_key

    def test_archive_response_row_count_reflects_actual_blob_not_stale_column(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        tmp_path,
        monkeypatch,
    ) -> None:
        """Pin the divergence-defense: if the live Postgres table
        was mutated outside the ingestion path (manual INSERT,
        connector backfill), ``DataTable.row_count`` is stale.
        The response MUST report what's in the parquet blob, not
        the stale DB column — operators making delete decisions
        on the wrong number is the compliance-misstep this test
        guards against."""
        from backend.modules.object_storage.local import LocalFilesystemBackend

        backend = LocalFilesystemBackend(tmp_path)
        _patch_backend(monkeypatch, backend)

        dt = _seed_table(
            db_session,
            project,
            pg_name="data_abcd1234_stale_count",
            rows=[{"id": 1, "name": "x"}, {"id": 2, "name": "y"}, {"id": 3, "name": "z"}],
        )
        # Stale the model column to mimic an out-of-band write.
        dt.row_count = 999
        db_session.add(dt)
        db_session.commit()

        res = admin_client.post(f"/api/admin/tables/{dt.id}/archive-to-parquet")
        assert res.status_code == 201
        # Response = actual rows in parquet (3), NOT the stale 999.
        assert res.json()["row_count"] == 3

    def test_missing_datatable_404(
        self,
        admin_client: TestClient,
    ) -> None:
        """A genuine missing-row case must surface as 404, not 503.
        Pin the routing: the helper raises DataTableArchiveError
        with 'not found' in the message, and the endpoint maps
        that branch to 404 (separate from the 503 fallback for
        transient backend failures)."""
        res = admin_client.post(f"/api/admin/tables/{uuid.uuid4()}/archive-to-parquet")
        assert res.status_code == 404

    def test_non_admin_forbidden(
        self,
        user_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        dt = _seed_table(
            db_session,
            project,
            pg_name="data_abcd1234_forbidden",
            rows=[],
        )
        res = user_client.post(f"/api/admin/tables/{dt.id}/archive-to-parquet")
        assert res.status_code == 403

    def test_tampered_pg_table_name_400(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        """Tampered ``pg_table_name`` is operator-fixable but
        cannot succeed without intervention — 400 (not 503)
        signals "don't retry; fix the row metadata first"."""
        dt = DataTable(
            id=uuid.uuid4(),
            project_id=project.id,
            display_name="Tampered",
            pg_table_name="not_a_valid_data_table_name",
            columns=[],
            row_count=0,
            source_filename="t.csv",
        )
        db_session.add(dt)
        db_session.commit()

        res = admin_client.post(f"/api/admin/tables/{dt.id}/archive-to-parquet")
        assert res.status_code == 400
        assert "allowlist" in res.json()["detail"]

    def test_backend_unavailable_503(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        monkeypatch,
    ) -> None:
        """Transient infrastructure failure → 503. The operator
        must NOT delete the live table; the 503 tells them the
        archive did not succeed."""
        import backend.modules.object_storage.factory as factory_mod

        def _broken():
            raise RuntimeError("storage backend not configured")

        dt = _seed_table(
            db_session,
            project,
            pg_name="data_abcd1234_503",
            rows=[{"id": 1, "name": "alpha"}],
        )
        # Broken only after seeding, which writes through the same storage.
        monkeypatch.setattr(factory_mod, "get_object_storage", _broken)
        res = admin_client.post(f"/api/admin/tables/{dt.id}/archive-to-parquet")
        assert res.status_code == 503

        # Row still has NULL key — operator can retry once the
        # backend is back.
        db_session.expire_all()
        refreshed = db_session.get(DataTable, dt.id)
        assert refreshed is not None
        assert refreshed.archived_parquet_key is None


class TestTableDeleteCleansArchive:
    def test_delete_table_purges_parquet_blob(
        self,
        admin_client: TestClient,
        db_session: Session,
        owner_engine,
        project: Project,
        tmp_path,
        monkeypatch,
    ) -> None:
        """Pin the cleanup wiring on ``DELETE /api/tables/{id}``:
        a previously-archived datatable must have its parquet
        blob purged before the row is hard-deleted. Without this
        the documented operator workflow (archive → verify →
        delete) leaves the parquet snapshot orphaned in object
        storage with no DB pointer — PHI floating with no audit
        trail of who can still access it."""
        from backend.modules.object_storage.local import LocalFilesystemBackend

        backend = LocalFilesystemBackend(tmp_path)
        _patch_backend(monkeypatch, backend)

        dt = _seed_table(
            db_session,
            project,
            pg_name="data_abcd1234_table_del",
            rows=[{"id": 1, "name": "alpha"}],
        )
        # Archive → verify the blob exists.
        res = admin_client.post(f"/api/admin/tables/{dt.id}/archive-to-parquet")
        assert res.status_code == 201
        key = res.json()["archived_parquet_key"]
        assert backend.exists(key)

        # Delete the table — operator's verify-then-delete step.
        res = admin_client.delete(f"/api/tables/{dt.id}")
        assert res.status_code == 204, res.text

        # Cleanup follows a committed deletion; it does not run before COMMIT.
        assert backend.exists(key)
        from backend.tests.support.table_storage_cleanup import drain_table_cleanup

        drain_table_cleanup(
            owner_engine, project.id, dt.id, monkeypatch, harness_session=db_session
        )
        assert not backend.exists(key)


class TestProjectDeleteCleanupQuery:
    """Pin the SQL projection that ``delete_project`` uses to
    collect parquet keys before purging. Without this, the
    project-delete cleanup step would silently miss archived
    rows and orphan PHI snapshots on the backend (parallel to
    the document-blob orphan concern).

    End-to-end project-delete test isn't viable: ``data_tables``
    rows have a non-cascade FK to ``projects``, so the project
    can't actually be deleted without external cleanup of the
    tables. The cleanup wiring runs BEFORE that delete, so we
    test the projection directly."""

    def test_select_picks_up_only_archived_rows_for_project(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        from sqlalchemy import select as sa_select

        # Three rows: one archived, one not, one in a different
        # project. The projection MUST return only the archived
        # row's key for THIS project.
        with schema_owner(db_session):
            db_session.execute(text('CREATE TABLE "data_abcd1234_proj_q1" (id INTEGER)'))
            db_session.execute(text('CREATE TABLE "data_abcd1234_proj_q2" (id INTEGER)'))
            db_session.execute(text('CREATE TABLE "data_abcd1234_proj_q3" (id INTEGER)'))
        archived = DataTable(
            id=uuid.uuid4(),
            project_id=project.id,
            display_name="archived",
            pg_table_name="data_abcd1234_proj_q1",
            columns=[],
            row_count=0,
            source_filename="a.csv",
            archived_parquet_key=f"datatables/{project.id}/{uuid.uuid4()}.parquet",
        )
        unarchived = DataTable(
            id=uuid.uuid4(),
            project_id=project.id,
            display_name="unarchived",
            pg_table_name="data_abcd1234_proj_q2",
            columns=[],
            row_count=0,
            source_filename="b.csv",
        )
        # A second project's archived row to confirm the WHERE
        # filter scopes correctly.
        other_proj = Project(
            id=uuid.uuid4(),
            name="other",
            description="",
            owner_id=project.owner_id,
        )
        db_session.add(other_proj)
        db_session.flush()
        other = DataTable(
            id=uuid.uuid4(),
            project_id=other_proj.id,
            display_name="other-archived",
            pg_table_name="data_abcd1234_proj_q3",
            columns=[],
            row_count=0,
            source_filename="c.csv",
            archived_parquet_key=f"datatables/{other_proj.id}/{uuid.uuid4()}.parquet",
        )
        db_session.add_all([archived, unarchived, other])
        db_session.commit()

        # Mirror exactly what ``delete_project`` does.
        keys = list(
            db_session.execute(
                sa_select(DataTable.archived_parquet_key).where(  # type: ignore[call-overload]
                    DataTable.project_id == project.id,  # type: ignore[arg-type]
                    DataTable.archived_parquet_key.is_not(None),  # type: ignore[union-attr]
                )
            )
            .scalars()
            .all()
        )
        assert keys == [archived.archived_parquet_key]
