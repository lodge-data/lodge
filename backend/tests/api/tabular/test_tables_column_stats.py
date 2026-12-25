"""Integration tests for /api/tables/{id}/columns/{name}/stats."""

from __future__ import annotations

import uuid

import pandas as pd
import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.core.security.sql_safety import build_data_table_name
from backend.core.tables.transactions import commit_snapshot
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.object_storage.local import LocalFilesystemBackend

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def local_blob_storage(monkeypatch, tmp_path):
    storage = LocalFilesystemBackend(tmp_path)
    monkeypatch.setattr(
        "backend.modules.object_storage.factory.get_object_storage", lambda: storage
    )


def _seed_typed_table(
    db_session: Session,
    project: Project,
    *,
    pg_name: str,
    rows: list[dict],
) -> DataTable:
    dt = DataTable(
        id=uuid.uuid4(),
        project_id=project.id,
        tenant_id=project.tenant_id,
        display_name="Probe",
        pg_table_name=pg_name,
        columns=[
            {"name": "id", "type": "INTEGER"},
            {"name": "label", "type": "TEXT"},
            {"name": "score", "type": "INTEGER"},
        ],
        row_count=len(rows),
        source_filename="probe.csv",
    )
    db_session.add(dt)
    db_session.flush()
    commit_snapshot(
        db_session,
        datatable_id=dt.id,
        df=pd.DataFrame(rows),
        schema_snapshot=dt.columns,
        idempotency_key=f"seed-{dt.id}",
    )
    db_session.commit()
    db_session.refresh(dt)
    return dt


class TestColumnStatistics:
    def test_returns_counts_min_max_for_numeric_column(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        dt = _seed_typed_table(
            db_session,
            project,
            pg_name=build_data_table_name(project.id, "stats_numeric"),
            rows=[
                {"id": 1, "label": "a", "score": 10},
                {"id": 2, "label": "b", "score": 20},
                {"id": 3, "label": "c", "score": 10},
                {"id": 4, "label": "d", "score": None},
            ],
        )
        res = admin_client.get(f"/api/tables/{dt.id}/columns/score/stats")
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["column_name"] == "score"
        assert body["row_count"] == 4
        assert body["non_null_count"] == 3
        assert body["null_count"] == 1
        assert body["distinct_non_null_count"] == 2
        assert body["duplicate_non_null_count"] == 1
        assert body["min_value"] == 10
        assert body["max_value"] == 20

    def test_404_when_table_missing(
        self,
        admin_client: TestClient,
    ) -> None:
        res = admin_client.get(f"/api/tables/{uuid.uuid4()}/columns/anything/stats")
        assert res.status_code == 404, res.text

    def test_400_when_column_unknown(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        dt = _seed_typed_table(
            db_session,
            project,
            pg_name=build_data_table_name(project.id, "stats_badcol"),
            rows=[{"id": 1, "label": "a", "score": 1}],
        )
        res = admin_client.get(f"/api/tables/{dt.id}/columns/does_not_exist/stats")
        assert res.status_code == 400, res.text
