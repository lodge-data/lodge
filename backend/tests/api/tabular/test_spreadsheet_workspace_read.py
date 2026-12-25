"""Spreadsheet workspace API tests."""

# ruff: noqa: F403,F405

from __future__ import annotations

from backend.tests.api.tabular.spreadsheet_workspace_helpers import *  # noqa: F403


class TestSpreadsheetWorkspaceRead:
    def test_list_filters_archived(
        self,
        admin_client: TestClient,
        async_redis,
        db_session: Session,
        project: Project,
    ) -> None:
        from datetime import datetime, timezone

        live = SpreadsheetWorkspace(
            project_id=project.id,
            name="Active",
            state_json={},
        )
        archived = SpreadsheetWorkspace(
            project_id=project.id,
            name="Archived",
            state_json={},
            archived_at=datetime.now(timezone.utc),
        )
        db_session.add_all([live, archived])
        db_session.commit()

        res = admin_client.get(f"/api/spreadsheet-workspaces?project_id={project.id}")
        names = {row["name"] for row in res.json()}
        assert names == {"Active"}

        res = admin_client.get(
            f"/api/spreadsheet-workspaces?project_id={project.id}&include_archived=true"
        )
        names = {row["name"] for row in res.json()}
        assert names == {"Active", "Archived"}

    def test_get_one(
        self,
        admin_client: TestClient,
        async_redis,
        db_session: Session,
        project: Project,
    ) -> None:
        ws = SpreadsheetWorkspace(
            project_id=project.id,
            name="Solo",
            state_json={"foo": "bar"},
        )
        db_session.add(ws)
        db_session.commit()
        res = admin_client.get(f"/api/spreadsheet-workspaces/{ws.id}")
        assert res.status_code == 200
        sheet = res.json()["state_json"]["sheets"]["sheet1"]
        assert sheet["rowCount"] == DEFAULT_WORKSHEET_ROW_COUNT
        assert sheet["columnCount"] == DEFAULT_WORKSHEET_COLUMN_COUNT

    def test_get_normalizes_legacy_bounds(
        self,
        admin_client: TestClient,
        async_redis,
        db_session: Session,
        project: Project,
    ) -> None:
        ws = SpreadsheetWorkspace(
            project_id=project.id,
            name="Legacy",
            state_json={
                "id": "workbook-1",
                "sheetOrder": ["sheet1"],
                "sheets": {
                    "sheet1": {
                        "id": "sheet1",
                        "rowCount": 20,
                        "columnCount": 7,
                        "cellData": {"0": {"6": {"v": "G"}}},
                    },
                },
            },
        )
        db_session.add(ws)
        db_session.commit()
        res = admin_client.get(f"/api/spreadsheet-workspaces/{ws.id}")
        assert res.status_code == 200
        sheet = res.json()["state_json"]["sheets"]["sheet1"]
        assert sheet["rowCount"] == DEFAULT_WORKSHEET_ROW_COUNT
        assert sheet["columnCount"] == DEFAULT_WORKSHEET_COLUMN_COUNT
        assert sheet["cellData"]["0"]["6"]["v"] == "G"

    def test_get_unknown_returns_404(
        self,
        admin_client: TestClient,
        async_redis,
    ) -> None:
        res = admin_client.get(f"/api/spreadsheet-workspaces/{uuid.uuid4()}")
        assert res.status_code == 404
