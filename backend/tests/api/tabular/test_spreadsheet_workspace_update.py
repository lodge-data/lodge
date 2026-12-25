"""Spreadsheet workspace API tests."""

# ruff: noqa: F403,F405

from __future__ import annotations

from backend.tests.api.tabular.spreadsheet_workspace_helpers import *  # noqa: F403


class TestSpreadsheetWorkspaceUpdate:
    def test_patch_state(
        self,
        admin_client: TestClient,
        async_redis,
        db_session: Session,
        project: Project,
    ) -> None:
        ws = SpreadsheetWorkspace(
            project_id=project.id,
            name="Editable",
            state_json={},
        )
        db_session.add(ws)
        db_session.commit()
        res = admin_client.patch(
            f"/api/spreadsheet-workspaces/{ws.id}",
            json={
                "state_json": {
                    "sheets": {
                        "sheet1": {
                            "cellData": {"0": {"0": {"v": 42}}},
                        },
                    },
                },
            },
        )
        assert res.status_code == 200
        sheet = res.json()["state_json"]["sheets"]["sheet1"]
        assert sheet["cellData"]["0"]["0"]["v"] == 42
        assert sheet["rowCount"] == DEFAULT_WORKSHEET_ROW_COUNT
        assert sheet["columnCount"] == DEFAULT_WORKSHEET_COLUMN_COUNT

    def test_patch_state_rejects_excel_bounds_overflow(
        self,
        admin_client: TestClient,
        async_redis,
        db_session: Session,
        project: Project,
    ) -> None:
        ws = SpreadsheetWorkspace(
            project_id=project.id,
            name="Editable",
            state_json={},
        )
        db_session.add(ws)
        db_session.commit()
        res = admin_client.patch(
            f"/api/spreadsheet-workspaces/{ws.id}",
            json={
                "state_json": {
                    "sheets": {
                        "sheet1": {
                            "rowCount": DEFAULT_WORKSHEET_ROW_COUNT + 1,
                            "cellData": {},
                        },
                    },
                },
            },
        )
        assert res.status_code == 422
        assert "Excel-compatible" in res.json()["detail"]

    def test_patch_state_resets_realtime_workbook_doc(
        self,
        admin_client: TestClient,
        async_redis,
        db_session: Session,
        project: Project,
    ) -> None:
        ws = SpreadsheetWorkspace(
            project_id=project.id,
            name="Realtime Editable",
            state_json={"old": True},
        )
        db_session.add(ws)
        db_session.flush()
        collab = CollabDocument(
            project_id=project.id,
            asset_kind=AssetKind.SPREADSHEET_WORKSPACE.value,
            asset_id=ws.id,
            doc_key="workbook",
            hocuspocus_name=f"{project.id}:spreadsheet_workspace:{ws.id}:workbook",
            schema_version=3,
            ydoc_state=b"\x00\xaa",
            materialized_json={"old": True},
        )
        db_session.add(collab)
        db_session.commit()

        next_state = {"sheets": {"sheet1": {"cellData": {"0": {"0": {"v": 42}}}}}}
        res = admin_client.patch(
            f"/api/spreadsheet-workspaces/{ws.id}",
            json={"state_json": next_state},
        )

        assert res.status_code == 200
        db_session.refresh(collab)
        assert collab.ydoc_state is None
        assert collab.schema_version == 4
        sheet = collab.materialized_json["sheets"]["sheet1"]
        assert sheet["cellData"]["0"]["0"]["v"] == 42
        assert sheet["rowCount"] == DEFAULT_WORKSHEET_ROW_COUNT
        assert sheet["columnCount"] == DEFAULT_WORKSHEET_COLUMN_COUNT

    def test_patch_name_strips_whitespace(
        self,
        admin_client: TestClient,
        async_redis,
        db_session: Session,
        project: Project,
    ) -> None:
        ws = SpreadsheetWorkspace(
            project_id=project.id,
            name="Old",
            state_json={},
        )
        db_session.add(ws)
        db_session.commit()
        res = admin_client.patch(
            f"/api/spreadsheet-workspaces/{ws.id}",
            json={"name": "  Renamed  "},
        )
        assert res.status_code == 200
        assert res.json()["name"] == "Renamed"

    def test_oversized_state_json_rejected(
        self,
        admin_client: TestClient,
        async_redis,
        db_session: Session,
        project: Project,
    ) -> None:
        # The PATCH path is the only direct write surface for
        # state_json (seed + materialize have row caps; agent's
        # write_cells has its own caps). A 12 MB payload exceeds the
        # 10 MB cap and must 413 instead of landing in JSONB.
        ws = SpreadsheetWorkspace(
            project_id=project.id,
            name="Editable",
            state_json={},
        )
        db_session.add(ws)
        db_session.commit()
        # 12 MB of "x" — well above the 10 MB cap.
        oversized = {"sheets": {"s1": {"cellData": {"0": {"0": {"v": "x" * (12 * 1024 * 1024)}}}}}}
        res = admin_client.patch(
            f"/api/spreadsheet-workspaces/{ws.id}",
            json={"state_json": oversized},
        )
        assert res.status_code == 413
        assert "exceeds" in res.json()["detail"]
