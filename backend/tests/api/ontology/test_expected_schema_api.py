"""Tests for expected-schema + drift endpoints."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable

pytestmark = pytest.mark.integration


def _table(
    session: Session,
    project: Project,
    columns: list[dict] | None = None,
    expected: list[dict] | None = None,
) -> DataTable:
    t = DataTable(
        project_id=project.id,
        display_name="t",
        pg_table_name=f"t_{uuid.uuid4().hex[:6]}",
        columns=columns or [{"name": "a", "type": "int"}],
        expected_schema=expected,
        row_count=0,
    )
    session.add(t)
    session.commit()
    session.refresh(t)
    return t


class TestDriftEndpoint:
    def test_no_expected_returns_null_diff(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        t = _table(db_session, project)
        body = admin_client.get(f"/api/tables/{t.id}/drift").json()
        assert body["expected"] is None
        assert body["diff"] is None

    def test_with_expected_returns_diff(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        t = _table(
            db_session,
            project,
            columns=[{"name": "a", "type": "int"}, {"name": "b", "type": "text"}],
            expected=[{"name": "a", "type": "int"}],
        )
        body = admin_client.get(f"/api/tables/{t.id}/drift").json()
        assert body["diff"] is not None
        assert body["diff"]["added"] == [{"name": "b", "type": "text"}]

    def test_non_owner_is_404(
        self,
        user_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        t = _table(db_session, project)
        res = user_client.get(f"/api/tables/{t.id}/drift")
        assert res.status_code == 404


class TestSetExpectedSchema:
    def test_put_and_clear(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        t = _table(db_session, project)
        pinned = [{"name": "a", "type": "int"}, {"name": "b", "type": "text"}]

        put = admin_client.put(
            f"/api/tables/{t.id}/expected-schema",
            json={"expected_schema": pinned},
        )
        assert put.status_code == 200
        assert put.json()["expected_schema"] == pinned

        clear = admin_client.put(
            f"/api/tables/{t.id}/expected-schema",
            json={"expected_schema": None},
        )
        assert clear.status_code == 200
        assert clear.json()["expected_schema"] is None

    def test_non_owner_is_404(
        self,
        user_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        t = _table(db_session, project)
        res = user_client.put(
            f"/api/tables/{t.id}/expected-schema",
            json={"expected_schema": []},
        )
        assert res.status_code == 404
