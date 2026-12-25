"""Integration tests for /api/tables/{id}/preview tiered-read."""

from __future__ import annotations

import uuid

import pandas as pd
import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.tests.api.admin.duckdb_query_layer_test_helpers import ingest

pytestmark = pytest.mark.integration


def _patch_backend(monkeypatch, backend) -> None:
    import backend.modules.object_storage.factory as factory_mod

    monkeypatch.setattr(factory_mod, "get_object_storage", lambda: backend)


def _clear_live_transaction(db_session: Session, dt: DataTable) -> None:
    """Force the archive tier on subsequent reads by clearing the
    DataTable's live transaction pointer so ``read_rows`` skips
    tier-1."""
    dt.live_transaction_id = None
    db_session.add(dt)
    db_session.commit()
    db_session.refresh(dt)


class TestPreviewTransaction:
    def test_preview_serves_from_transaction_with_source_tag(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        dt = ingest(
            db_session,
            project,
            pd.DataFrame({"id": [1, 2], "name": ["alpha", "beta"]}),
            "pv_txn",
        )
        db_session.commit()
        db_session.refresh(dt)

        res = admin_client.get(f"/api/tables/{dt.id}/preview?limit=20")
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["source"] == "transaction"
        assert len(body["rows"]) == 2
        assert "id" in body["columns"]
        assert "name" in body["columns"]

    def test_preview_accepts_hydration_page_size(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        """The spreadsheet workspace hydrates server-backed tables in
        1000-row pages; the endpoint accepts that limit and still
        rejects anything larger."""
        dt = ingest(
            db_session,
            project,
            pd.DataFrame({"id": [1, 2], "name": ["alpha", "beta"]}),
            "pv_txn_page_size",
        )
        db_session.commit()
        db_session.refresh(dt)

        accepted = admin_client.get(f"/api/tables/{dt.id}/preview?limit=1000")
        assert accepted.status_code == 200, accepted.text
        assert len(accepted.json()["rows"]) == 2

        rejected = admin_client.get(f"/api/tables/{dt.id}/preview?limit=1001")
        assert rejected.status_code == 422, rejected.text

    def test_preview_pages_without_truncating_source(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        dt = ingest(
            db_session,
            project,
            pd.DataFrame({"id": [1, 2, 3, 4, 5]}),
            "pv_pages",
        )
        db_session.commit()
        db_session.refresh(dt)

        middle = admin_client.get(f"/api/tables/{dt.id}/preview", params={"limit": 2, "offset": 2})
        assert middle.status_code == 200, middle.text
        assert [row["id"] for row in middle.json()["rows"]] == [3, 4]
        assert middle.json()["offset"] == 2
        assert middle.json()["has_more"] is True
        assert middle.json()["total_rows"] == 5

        final = admin_client.get(f"/api/tables/{dt.id}/preview", params={"limit": 2, "offset": 4})
        assert final.status_code == 200, final.text
        assert [row["id"] for row in final.json()["rows"]] == [5]
        assert final.json()["has_more"] is False


class TestPreviewFallThrough:
    def test_preview_falls_through_to_archive_when_transaction_gone(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        tmp_path,
        monkeypatch,
    ) -> None:
        """Operator workflow: archive then drop the transaction. The
        endpoint must transparently serve the archived rows so
        existing UI doesn't dead-end with a 5xx."""
        from backend.core.tables.storage.archive import archive_to_parquet
        from backend.modules.object_storage.local import LocalFilesystemBackend

        backend = LocalFilesystemBackend(tmp_path)
        _patch_backend(monkeypatch, backend)

        dt = ingest(
            db_session,
            project,
            pd.DataFrame({"id": [1], "name": ["alpha"]}),
            "pv_arc",
        )
        db_session.commit()
        db_session.refresh(dt)
        # Archive the live rows, then drop the transaction pointer.
        archive_to_parquet(db_session, dt.id)
        db_session.commit()
        db_session.refresh(dt)
        _clear_live_transaction(db_session, dt)

        res = admin_client.get(f"/api/tables/{dt.id}/preview?limit=20")
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["source"] == "archive"
        assert len(body["rows"]) == 1
        assert body["rows"][0]["id"] == 1

    def test_archive_preview_honors_offset(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        tmp_path,
        monkeypatch,
    ) -> None:
        from backend.core.tables.storage.archive import archive_to_parquet
        from backend.modules.object_storage.local import LocalFilesystemBackend

        backend = LocalFilesystemBackend(tmp_path)
        _patch_backend(monkeypatch, backend)
        dt = ingest(
            db_session,
            project,
            pd.DataFrame({"id": [1, 2, 3, 4]}),
            "pv_arc_pages",
        )
        db_session.commit()
        db_session.refresh(dt)
        archive_to_parquet(db_session, dt.id)
        db_session.commit()
        db_session.refresh(dt)
        _clear_live_transaction(db_session, dt)

        res = admin_client.get(
            f"/api/tables/{dt.id}/preview", params={"limit": 2, "offset": 1}
        )

        assert res.status_code == 200, res.text
        assert [row["id"] for row in res.json()["rows"]] == [2, 3]
        assert res.json()["has_more"] is True


class TestPreviewErrors:
    def test_missing_datatable_404(
        self,
        admin_client: TestClient,
    ) -> None:
        res = admin_client.get(f"/api/tables/{uuid.uuid4()}/preview")
        assert res.status_code == 404

    def test_transaction_gone_no_archive_returns_410(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        """410 Gone is the right status for "data once existed and is
        no longer available" — a flat 500 conflates this unrecoverable
        state with transient backend hiccups, and 404 conflates it with
        "DataTable row never existed at all." The distinct codes let the
        UI render distinct operator messaging."""
        dt = ingest(
            db_session,
            project,
            pd.DataFrame({"id": [1], "name": ["x"]}),
            "pv_lost",
        )
        db_session.commit()
        db_session.refresh(dt)
        # Clear the transaction without archiving.
        _clear_live_transaction(db_session, dt)

        res = admin_client.get(f"/api/tables/{dt.id}/preview")
        assert res.status_code == 410
        assert "row data has been lost" in res.json()["detail"]
