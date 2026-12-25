"""Spreadsheet workspace API tests."""

# ruff: noqa: F403,F405

from __future__ import annotations

from backend.tests.api.tabular.spreadsheet_workspace_helpers import *  # noqa: F403


class TestSpreadsheetWorkspaceDelete:
    def test_delete_returns_204(
        self,
        admin_client: TestClient,
        async_redis,
        db_session: Session,
        project: Project,
    ) -> None:
        ws = SpreadsheetWorkspace(
            project_id=project.id,
            name="Doomed",
            state_json={},
        )
        db_session.add(ws)
        db_session.commit()
        res = admin_client.delete(f"/api/spreadsheet-workspaces/{ws.id}")
        assert res.status_code == 204
        assert admin_client.get(f"/api/spreadsheet-workspaces/{ws.id}").status_code == 404
