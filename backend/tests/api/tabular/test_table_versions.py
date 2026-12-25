"""Integration tests for the datatable snapshot endpoints."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlmodel import Session

from backend.core.security.sql_safety import build_data_table_name, is_valid_data_table_name
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.tests.support.owner_privileges import schema_owner

pytestmark = pytest.mark.integration


def _make_pg_table(session: Session, pg_name: str) -> None:
    # Every seeded table gets a real project-scoped name; the
    # snapshot builder rejects anything not matching
    # PG_DATA_TABLE_RE, which is the same allowlist that guards
    # production callers.
    assert is_valid_data_table_name(pg_name)
    with schema_owner(session):
        session.execute(text(f'CREATE TABLE "{pg_name}" (id INTEGER, name TEXT)'))
    for i in range(3):
        session.execute(
            text(f'INSERT INTO "{pg_name}" (id, name) VALUES (:id, :name)'),
            {"id": i, "name": f"row{i}"},
        )
    session.commit()


def _seed_table(db_session: Session, project: Project, *, suffix: str) -> DataTable:
    pg_name = build_data_table_name(project.id, suffix)
    _make_pg_table(db_session, pg_name)
    dt = DataTable(
        id=uuid.uuid4(),
        project_id=project.id,
        display_name="T",
        pg_table_name=pg_name,
        columns=[{"name": "id", "type": "INTEGER"}, {"name": "name", "type": "TEXT"}],
        row_count=3,
        source_filename="t.csv",
    )
    db_session.add(dt)
    db_session.commit()
    db_session.refresh(dt)
    return dt


class TestCreateSnapshot:
    def test_manual_snapshot_creates_version(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        dt = _seed_table(db_session, project, suffix="create")
        res = admin_client.post(
            f"/api/tables/{dt.id}/versions",
            json={"label": "before-merge"},
        )
        assert res.status_code == 201, res.text
        body = res.json()
        assert body["version_number"] == 1
        assert body["label"] == "before-merge"
        assert body["asset_kind"] == "datatable"

    def test_snapshot_without_body_works(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        dt = _seed_table(db_session, project, suffix="nobody")
        res = admin_client.post(f"/api/tables/{dt.id}/versions")
        assert res.status_code == 201
        assert res.json()["label"] is None

    def test_404_on_missing_table(self, admin_client: TestClient) -> None:
        res = admin_client.post(f"/api/tables/{uuid.uuid4()}/versions")
        assert res.status_code == 404

    def test_label_longer_than_256_chars_rejected(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        # Pydantic max_length on the request schema catches this
        # at the boundary before the ORM would reject it on write.
        dt = _seed_table(db_session, project, suffix="toolong")
        res = admin_client.post(
            f"/api/tables/{dt.id}/versions",
            json={"label": "x" * 257},
        )
        assert res.status_code == 422


class TestListSnapshots:
    def test_empty_list_when_no_snapshots(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        dt = _seed_table(db_session, project, suffix="empty")
        res = admin_client.get(f"/api/tables/{dt.id}/versions")
        assert res.status_code == 200
        assert res.json() == []

    def test_lists_newest_first(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        dt = _seed_table(db_session, project, suffix="order")
        admin_client.post(f"/api/tables/{dt.id}/versions", json={"label": "a"})
        admin_client.post(f"/api/tables/{dt.id}/versions", json={"label": "b"})
        admin_client.post(f"/api/tables/{dt.id}/versions", json={"label": "c"})
        res = admin_client.get(f"/api/tables/{dt.id}/versions")
        versions = res.json()
        assert [v["version_number"] for v in versions] == [3, 2, 1]
        assert [v["label"] for v in versions] == ["c", "b", "a"]

    def test_summary_omits_snapshot_blob(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        # Summary responses are intentionally light — snapshot
        # payload is fetched only on the detail endpoint so the
        # history UI can render a long timeline cheaply.
        dt = _seed_table(db_session, project, suffix="slim")
        admin_client.post(f"/api/tables/{dt.id}/versions")
        res = admin_client.get(f"/api/tables/{dt.id}/versions")
        assert "snapshot" not in res.json()[0]


class TestCountSnapshots:
    def test_exact_count(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        dt = _seed_table(db_session, project, suffix="count")
        admin_client.post(f"/api/tables/{dt.id}/versions")
        admin_client.post(f"/api/tables/{dt.id}/versions")
        res = admin_client.get(f"/api/tables/{dt.id}/versions/count")
        assert res.status_code == 200
        assert res.json() == {"count": 2}


class TestReadSnapshot:
    def test_read_full_snapshot(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from backend.core.tables.storage import tiered_read
        from backend.core.tables.storage.row_read import TieredReadResult

        dt = _seed_table(db_session, project, suffix="full")
        monkeypatch.setattr(
            tiered_read,
            "read_rows",
            lambda _session, _table, *, limit: TieredReadResult(
                rows=[{"id": index, "name": f"row{index}"} for index in range(3)],
                columns=["id", "name"],
                source="transaction",
            ),
        )
        created = admin_client.post(f"/api/tables/{dt.id}/versions").json()
        res = admin_client.get(f"/api/tables/{dt.id}/versions/{created['id']}")
        assert res.status_code == 200
        snapshot = res.json()["snapshot"]
        assert snapshot["row_count"] == 3
        assert snapshot["display_name"] == "T"
        assert len(snapshot["sample_rows"]) == 3

    def test_404_on_missing_version(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        dt = _seed_table(db_session, project, suffix="missing")
        res = admin_client.get(f"/api/tables/{dt.id}/versions/{uuid.uuid4()}")
        assert res.status_code == 404


class TestCrossTableIsolation:
    def test_cannot_read_other_tables_version_via_url_swap(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        # Defense-in-depth: a caller with project access
        # swaps two table_ids in the URL. The route must 404
        # on a version whose asset_id doesn't match the URL's
        # table_id, not leak one table's snapshot through
        # another's route.
        dt_a = _seed_table(db_session, project, suffix="a")
        dt_b = _seed_table(db_session, project, suffix="b")
        version_of_a = admin_client.post(f"/api/tables/{dt_a.id}/versions").json()
        res = admin_client.get(f"/api/tables/{dt_b.id}/versions/{version_of_a['id']}")
        assert res.status_code == 404
