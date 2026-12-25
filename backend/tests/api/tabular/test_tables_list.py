from __future__ import annotations

from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.models.tables.data_tables import STORAGE_FORMAT_ICEBERG, DataTable

pytestmark = pytest.mark.integration


def _table(project: Project, name: str) -> DataTable:
    suffix = name.lower().replace(" ", "_")
    return DataTable(
        project_id=project.id,
        display_name=name,
        pg_table_name=f"data_{project.id.hex[:8]}_{suffix}",
        columns=[{"name": "id", "type": "integer"}],
        row_count=1,
        source_filename=f"{suffix}.csv",
        status="active",
    )


class TestListTables:
    def test_list_hides_archived_by_default(
        self,
        admin_client: TestClient,
        async_redis,
        db_session: Session,
        project: Project,
    ) -> None:
        active = _table(project, "Active table")
        archived = _table(project, "Archived table")
        archived.archived_at = datetime.now(timezone.utc)
        db_session.add(active)
        db_session.add(archived)
        db_session.commit()

        response = admin_client.get(f"/api/tables?project_id={project.id}")

        assert response.status_code == 200, response.text
        names = {row["display_name"] for row in response.json()}
        assert "Active table" in names
        assert "Archived table" not in names

    def test_list_can_include_archived(
        self,
        admin_client: TestClient,
        async_redis,
        db_session: Session,
        project: Project,
    ) -> None:
        archived = _table(project, "Archived table")
        archived.archived_at = datetime.now(timezone.utc)
        db_session.add(archived)
        db_session.commit()

        response = admin_client.get(f"/api/tables?project_id={project.id}&include_archived=true")

        assert response.status_code == 200, response.text
        rows = {row["display_name"]: row for row in response.json()}
        assert "Archived table" in rows
        assert rows["Archived table"]["archived_at"] is not None

    def test_list_can_omit_schema_columns(
        self,
        admin_client: TestClient,
        async_redis,
        db_session: Session,
        project: Project,
    ) -> None:
        table = _table(project, "Wide table")
        table.expected_schema = [{"name": "id", "type": "integer"}]
        table.schema_overrides = {"id": "BIGINT"}
        db_session.add(table)
        db_session.commit()

        response = admin_client.get(
            f"/api/tables?project_id={project.id}&include_columns=false"
        )

        assert response.status_code == 200, response.text
        rows = response.json()
        assert len(rows) == 1
        assert rows[0]["columns"] == []
        assert rows[0]["expected_schema"] is None
        assert rows[0]["schema_overrides"] is None


class TestGetTable:
    def test_get_can_return_bounded_schema_preview(
        self,
        admin_client: TestClient,
        async_redis,
        db_session: Session,
        project: Project,
    ) -> None:
        table = _table(project, "Wide table")
        table.columns = [
            {"name": f"column_{index}", "type": "text"} for index in range(250)
        ]
        db_session.add(table)
        db_session.commit()

        response = admin_client.get(f"/api/tables/{table.id}?columns_limit=4")

        assert response.status_code == 200, response.text
        body = response.json()
        assert body["column_count"] == 250
        assert [column["name"] for column in body["columns"]] == [
            "column_0",
            "column_1",
            "column_2",
            "column_3",
        ]

    def test_get_can_skip_iceberg_maintenance_inspection(
        self,
        admin_client: TestClient,
        async_redis,
        db_session: Session,
        monkeypatch: pytest.MonkeyPatch,
        project: Project,
    ) -> None:
        table = _table(project, "Iceberg table")
        table.storage_format = STORAGE_FORMAT_ICEBERG
        db_session.add(table)
        db_session.commit()

        def fail_inspection(_table: DataTable) -> dict:
            raise AssertionError("maintenance inspection should be skipped")

        monkeypatch.setattr(
            "backend.core.tables.iceberg.maintenance.inspect_iceberg_maintenance",
            fail_inspection,
        )

        response = admin_client.get(
            f"/api/tables/{table.id}?include_maintenance=false"
        )

        assert response.status_code == 200, response.text
        assert response.json()["iceberg_maintenance"] is None
