"""Tests for the /tables/{id}/schema-history endpoint."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.schema_history import record_schema_snapshot

pytestmark = pytest.mark.integration


def _table(session: Session, project: Project) -> DataTable:
    t = DataTable(
        project_id=project.id,
        display_name="t",
        pg_table_name=f"t_{uuid.uuid4().hex[:6]}",
        columns=[],
        row_count=0,
    )
    session.add(t)
    session.commit()
    session.refresh(t)
    return t


class TestSchemaHistoryAPI:
    def test_empty_history(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        t = _table(db_session, project)
        res = admin_client.get(f"/api/tables/{t.id}/schema-history")
        assert res.status_code == 200
        assert res.json() == {"snapshots": []}

    def test_ordered_newest_first_with_diffs(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        t = _table(db_session, project)
        record_schema_snapshot(
            db_session,
            datatable_id=t.id,
            tenant_id=project.tenant_id,
            columns=[{"name": "a", "type": "int"}],
        )
        db_session.commit()
        record_schema_snapshot(
            db_session,
            datatable_id=t.id,
            tenant_id=project.tenant_id,
            columns=[
                {"name": "a", "type": "int"},
                {"name": "b", "type": "text"},
            ],
        )
        db_session.commit()

        res = admin_client.get(f"/api/tables/{t.id}/schema-history")
        snaps = res.json()["snapshots"]
        assert len(snaps) == 2
        # Newest first.
        newest = snaps[0]
        assert newest["diff"]["added"] == [{"name": "b", "type": "text"}]
        assert newest["diff"]["removed"] == []
        # Oldest snapshot carries the zero-point shape as "added" —
        # UI renders it as "initial capture".
        oldest = snaps[1]
        assert oldest["diff"]["added"] == [{"name": "a", "type": "int"}]

    def test_type_change_surfaces(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        t = _table(db_session, project)
        record_schema_snapshot(
            db_session,
            datatable_id=t.id,
            tenant_id=project.tenant_id,
            columns=[{"name": "a", "type": "int"}],
        )
        db_session.commit()
        record_schema_snapshot(
            db_session,
            datatable_id=t.id,
            tenant_id=project.tenant_id,
            columns=[{"name": "a", "type": "bigint"}],
        )
        db_session.commit()

        res = admin_client.get(f"/api/tables/{t.id}/schema-history")
        newest = res.json()["snapshots"][0]
        assert newest["diff"]["type_changed"] == [
            {"name": "a", "from_type": "int", "to_type": "bigint"}
        ]

    def test_non_owner_is_404(
        self,
        user_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        t = _table(db_session, project)
        res = user_client.get(f"/api/tables/{t.id}/schema-history")
        assert res.status_code == 404

    def test_missing_table_is_404(self, admin_client: TestClient) -> None:
        res = admin_client.get(f"/api/tables/{uuid.uuid4()}/schema-history")
        assert res.status_code == 404

    def test_limit_caps_result(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        t = _table(db_session, project)
        for i in range(5):
            record_schema_snapshot(
                db_session,
                datatable_id=t.id,
                tenant_id=project.tenant_id,
                columns=[{"name": f"c{i}", "type": "int"}],
            )
            db_session.commit()

        res = admin_client.get(f"/api/tables/{t.id}/schema-history?limit=2")
        assert len(res.json()["snapshots"]) == 2
