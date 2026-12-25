"""Spreadsheet workspace API tests."""

# ruff: noqa: F403,F405

from __future__ import annotations

import uuid

import pytest

from backend.tests.api.tabular.spreadsheet_workspace_helpers import *  # noqa: F403


class TestSpreadsheetWorkspaceActions:
    def test_oversized_action_is_rejected_before_loading_workbook(
        self, admin_client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def fail():
            pytest.fail("oversized action reached the workbook session")

        monkeypatch.setattr("backend.api.spreadsheet_workspace.crud.actions.get_session", fail)
        res = admin_client.post(
            f"/api/spreadsheet-workspaces/{uuid.uuid4()}/actions",
            json={"action": "clear_range", "range": "A1:Z2000000"},
        )
        assert res.status_code == 422, res.text

    def test_action_endpoint_applies_workbook_action_and_resets_realtime(
        self,
        admin_client: TestClient,
        async_redis,
        db_session: Session,
        project: Project,
    ) -> None:
        ws = SpreadsheetWorkspace(
            project_id=project.id,
            name="Actionable",
            state_json={
                "sheetOrder": ["sheet1"],
                "sheets": {"sheet1": {"id": "sheet1", "name": "Sheet1", "cellData": {}}},
            },
        )
        db_session.add(ws)
        db_session.flush()
        collab = CollabDocument(
            project_id=project.id,
            asset_kind=AssetKind.SPREADSHEET_WORKSPACE.value,
            asset_id=ws.id,
            doc_key="workbook",
            hocuspocus_name=f"{project.id}:spreadsheet_workspace:{ws.id}:workbook",
            schema_version=2,
            ydoc_state=b"\x00\xaa",
            materialized_json={"old": True},
        )
        db_session.add(collab)
        db_session.commit()

        res = admin_client.post(
            f"/api/spreadsheet-workspaces/{ws.id}/actions",
            json={
                "action": "write_range",
                "sheet_id": "sheet1",
                "range": "A1:B2",
                "values": [["Ticker", "Close"], ["BTC", 65000]],
            },
        )

        assert res.status_code == 200, res.text
        body = res.json()
        assert body["applied_action"] == "write_range"
        assert body["affected_sheets"] == ["sheet1"]
        assert body["state_json"]["sheets"]["sheet1"]["cellData"]["1"]["1"]["v"] == 65000
        assert body["workspace"]["state_json"]["sheets"]["sheet1"]["rowCount"] == (
            DEFAULT_WORKSHEET_ROW_COUNT
        )
        db_session.refresh(collab)
        assert collab.ydoc_state is None
        assert collab.schema_version == 3
        assert collab.materialized_json["sheets"]["sheet1"]["cellData"]["0"]["0"]["v"] == "Ticker"

    def test_action_endpoint_rejects_formula_without_cached_value(
        self,
        admin_client: TestClient,
        async_redis,
        db_session: Session,
        project: Project,
    ) -> None:
        ws = SpreadsheetWorkspace(
            project_id=project.id,
            name="Formula",
            state_json={
                "sheetOrder": ["sheet1"],
                "sheets": {"sheet1": {"id": "sheet1", "name": "Sheet1", "cellData": {}}},
            },
        )
        db_session.add(ws)
        db_session.commit()

        res = admin_client.post(
            f"/api/spreadsheet-workspaces/{ws.id}/actions",
            json={
                "action": "write_range",
                "sheet_id": "sheet1",
                "range": "A1",
                "values": [[{"f": "=1+1"}]],
            },
        )

        assert res.status_code == 422
        assert "cached" in res.json()["detail"]

    def test_action_endpoint_rejects_project_without_access(
        self,
        user_client: TestClient,
        async_redis,
        db_session: Session,
        project: Project,
    ) -> None:
        ws = SpreadsheetWorkspace(
            project_id=project.id,
            name="Private",
            state_json={"sheetOrder": ["sheet1"], "sheets": {"sheet1": {"id": "sheet1"}}},
        )
        db_session.add(ws)
        db_session.commit()

        res = user_client.post(
            f"/api/spreadsheet-workspaces/{ws.id}/actions",
            json={
                "action": "write_range",
                "sheet_id": "sheet1",
                "range": "A1",
                "values": [["nope"]],
            },
        )

        assert res.status_code == 404
