"""Spreadsheet workspace API tests."""

# ruff: noqa: F403,F405

from __future__ import annotations

from contextlib import nullcontext

from backend.core.tables.iceberg import metered_fileio
from backend.models.tenants.tenants import Tenant
from backend.tests.api.tabular.spreadsheet_workspace_helpers import *  # noqa: F403


@pytest.fixture(autouse=True)
def _disable_unrelated_resource_metering(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(metered_fileio, "resource_operation", lambda **_kwargs: nullcontext())


class TestSpreadsheetWorkspaceMaterialize:
    """POST /spreadsheet-workspaces/{id}/materialize writes the
    Univer workbook state back to the bound DataTable as a new
    parquet transaction. Covers the round-trip that makes a
    bound spreadsheet functional end-to-end."""

    def _bound_workspace(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        workbook_state: dict,
        df_seed: pd.DataFrame,
    ) -> tuple[uuid.UUID, uuid.UUID]:
        if db_session.get(Tenant, project.tenant_id) is None:
            db_session.add(
                Tenant(
                    id=project.tenant_id,
                    name="Spreadsheet materialize tenant",
                    slug="spreadsheet-materialize-tenant",
                )
            )
            db_session.commit()
        df_seed.columns = list(df_seed.columns)
        dt = create_table_from_dataframe(
            session=db_session,
            project_id=project.id,
            display_name="bound_for_materialize",
            df=df_seed,
            source_filename="seed.csv",
        )
        ws = SpreadsheetWorkspace(
            project_id=project.id,
            name="Bound",
            data_source_kind="datatable",
            data_source_id=dt.id,
            seeded_transaction_id=dt.live_transaction_id,
            state_json=workbook_state,
        )
        db_session.add(ws)
        db_session.commit()
        return ws.id, dt.id

    def test_round_trip_writes_new_transaction(
        self,
        admin_client: TestClient,
        async_redis,
        db_session: Session,
        project: Project,
    ) -> None:
        from backend.core.tables.duckdb import read_datatable_rows

        # Seed the DataTable with the original rows.
        df_seed = pd.DataFrame({"name": ["alice", "bob"], "age": [30, 25]})
        # Edit the workbook state — change alice's age, add a row.
        workbook = {
            "id": "wb-1",
            "sheetOrder": ["s1"],
            "sheets": {
                "s1": {
                    "id": "s1",
                    "name": "Sheet1",
                    "rowCount": 4,
                    "columnCount": 2,
                    "cellData": {
                        "0": {"0": {"v": "name"}, "1": {"v": "age"}},
                        "1": {"0": {"v": "alice"}, "1": {"v": 31}},
                        "2": {"0": {"v": "bob"}, "1": {"v": 25}},
                        "3": {"0": {"v": "carol"}, "1": {"v": 40}},
                    },
                }
            },
        }
        ws_id, dt_id = self._bound_workspace(admin_client, db_session, project, workbook, df_seed)
        original_tx = db_session.get(DataTable, dt_id).live_transaction_id  # noqa: F841

        res = admin_client.post(f"/api/spreadsheet-workspaces/{ws_id}/materialize")
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["datatable_id"] == str(dt_id)
        assert body["row_count"] == 3
        new_tx = uuid.UUID(body["transaction_id"])

        # The DataTable's live transaction advanced.
        db_session.expire_all()
        dt = db_session.get(DataTable, dt_id)
        assert dt is not None
        assert dt.live_transaction_id == new_tx
        assert dt.row_count == 3

        # The new transaction's rows reflect the workbook edits.
        result = read_datatable_rows(db_session, dt)
        rows_by_name = {r["name"]: r["age"] for r in result.rows}
        assert rows_by_name == {"alice": 31, "bob": 25, "carol": 40}

    def test_visible_snapshot_materializes_without_rewriting_workspace(
        self,
        admin_client: TestClient,
        async_redis,
        db_session: Session,
        project: Project,
    ) -> None:
        from backend.core.tables.duckdb import read_datatable_rows

        persisted = {
            "id": "wb",
            "sheetOrder": ["s1"],
            "sheets": {
                "s1": {
                    "id": "s1",
                    "name": "Sheet1",
                    "cellData": {
                        "0": {"0": {"v": "name"}},
                        "1": {"0": {"v": "persisted"}},
                    },
                }
            },
        }
        visible = {
            **persisted,
            "sheets": {
                "s1": {
                    **persisted["sheets"]["s1"],
                    "cellData": {
                        "0": {"0": {"v": "name"}},
                        "1": {"0": {"v": "visible"}},
                    },
                }
            },
        }
        ws_id, dt_id = self._bound_workspace(
            admin_client,
            db_session,
            project,
            persisted,
            pd.DataFrame({"name": ["seed"]}),
        )

        res = admin_client.post(
            f"/api/spreadsheet-workspaces/{ws_id}/materialize",
            json={"state_json": visible},
        )

        assert res.status_code == 200, res.text
        db_session.expire_all()
        workspace = db_session.get(SpreadsheetWorkspace, ws_id)
        assert workspace is not None
        assert workspace.state_json == persisted
        datatable = db_session.get(DataTable, dt_id)
        assert datatable is not None
        rows = read_datatable_rows(db_session, datatable).rows
        assert [row["name"] for row in rows] == ["visible"]

    def test_blank_workspace_rejected(
        self,
        admin_client: TestClient,
        async_redis,
        db_session: Session,
        project: Project,
    ) -> None:
        ws = SpreadsheetWorkspace(
            project_id=project.id,
            name="Blank",
            data_source_kind="blank",
            state_json={},
        )
        db_session.add(ws)
        db_session.commit()
        res = admin_client.post(f"/api/spreadsheet-workspaces/{ws.id}/materialize")
        assert res.status_code == 422
        assert "bound" in res.text.lower()

    def test_server_backed_workspace_cannot_overwrite_source(
        self,
        admin_client: TestClient,
        async_redis,
        db_session: Session,
        project: Project,
    ) -> None:
        state = {
            "custom": {
                "lodge": {
                    "view_mode": "server_backed",
                    "data_table_id": str(uuid.uuid4()),
                }
            }
        }
        ws_id, _ = self._bound_workspace(
            admin_client,
            db_session,
            project,
            state,
            pd.DataFrame({"x": [1, 2]}),
        )

        res = admin_client.post(f"/api/spreadsheet-workspaces/{ws_id}/materialize")

        assert res.status_code == 422
        assert "read-only" in res.text.lower()

    def test_document_backed_workspace_rejected(
        self,
        admin_client: TestClient,
        async_redis,
        db_session: Session,
        project: Project,
    ) -> None:
        doc = Document(
            project_id=project.id,
            title="Budget.xlsx",
            source_path="drive/budget",
            mime_type=_XLSX_MIME,
            kind="structured",
            processing_status="complete",
            original_blob_key=f"documents/{project.id}/{uuid.uuid4()}.bin",
        )
        ws = SpreadsheetWorkspace(
            project_id=project.id,
            name="Source workbook",
            data_source_kind="document",
            source_document_id=doc.id,
            state_json={"sheetOrder": ["sheet1"], "sheets": {"sheet1": {"id": "sheet1"}}},
        )
        db_session.add(doc)
        db_session.add(ws)
        db_session.commit()

        res = admin_client.post(f"/api/spreadsheet-workspaces/{ws.id}/materialize")
        assert res.status_code == 422
        assert "datatable" in res.text.lower()

    def test_unknown_workspace_returns_404(
        self,
        admin_client: TestClient,
        async_redis,
    ) -> None:
        res = admin_client.post(f"/api/spreadsheet-workspaces/{uuid.uuid4()}/materialize")
        assert res.status_code == 404

    def test_viewer_cannot_materialize(
        self,
        admin_client: TestClient,
        user_client: TestClient,
        async_redis,
        db_session: Session,
        project: Project,
        normal_user: User,
    ) -> None:
        from backend.modules.permissions.members import add_member

        df_seed = pd.DataFrame({"x": [1]})
        workbook = {
            "id": "wb",
            "sheetOrder": ["s1"],
            "sheets": {
                "s1": {
                    "id": "s1",
                    "name": "Sheet1",
                    "cellData": {
                        "0": {"0": {"v": "x"}},
                        "1": {"0": {"v": 2}},
                    },
                }
            },
        }
        ws_id, _ = self._bound_workspace(admin_client, db_session, project, workbook, df_seed)
        add_member(
            db_session,
            project_id=project.id,
            user_id=normal_user.id,
            role="viewer",
        )
        db_session.commit()

        res = user_client.post(f"/api/spreadsheet-workspaces/{ws_id}/materialize")
        assert res.status_code == 404

    def test_empty_workbook_rejected(
        self,
        admin_client: TestClient,
        async_redis,
        db_session: Session,
        project: Project,
    ) -> None:
        df_seed = pd.DataFrame({"x": [1]})
        # Bind to a DataTable but leave the workbook state empty.
        ws_id, _ = self._bound_workspace(admin_client, db_session, project, {}, df_seed)
        res = admin_client.post(f"/api/spreadsheet-workspaces/{ws_id}/materialize")
        assert res.status_code == 422
        assert "no data rows" in res.text.lower()

    def test_archived_target_rejected(
        self,
        admin_client: TestClient,
        async_redis,
        db_session: Session,
        project: Project,
    ) -> None:
        """Archiving the bound DataTable AFTER the workspace was
        bound + state edited must not silently un-archive on
        materialize. Mirrors create_table_from_dataframe's
        target_datatable_id archived guard."""
        from datetime import datetime, timezone

        df_seed = pd.DataFrame({"x": [1]})
        workbook = {
            "id": "wb",
            "sheetOrder": ["s1"],
            "sheets": {
                "s1": {
                    "id": "s1",
                    "name": "Sheet1",
                    "cellData": {
                        "0": {"0": {"v": "x"}},
                        "1": {"0": {"v": 1}},
                    },
                }
            },
        }
        ws_id, dt_id = self._bound_workspace(admin_client, db_session, project, workbook, df_seed)
        dt = db_session.get(DataTable, dt_id)
        dt.archived_at = datetime.now(timezone.utc)
        db_session.add(dt)
        db_session.commit()

        res = admin_client.post(f"/api/spreadsheet-workspaces/{ws_id}/materialize")
        assert res.status_code == 422
        assert "archived" in res.text.lower()

    def test_header_only_workbook_allowed(
        self,
        admin_client: TestClient,
        async_redis,
        db_session: Session,
        project: Project,
    ) -> None:
        """Materializing a workbook with a header row but zero
        data rows commits the column shape as a zero-row
        transaction. This is the operator-facing equivalent of a
        connector cycle that emits no records — schema still
        propagates."""
        df_seed = pd.DataFrame({"x": [1]})
        workbook = {
            "id": "wb",
            "sheetOrder": ["s1"],
            "sheets": {
                "s1": {
                    "id": "s1",
                    "name": "Sheet1",
                    "cellData": {"0": {"0": {"v": "name"}, "1": {"v": "value"}}},
                }
            },
        }
        ws_id, _ = self._bound_workspace(admin_client, db_session, project, workbook, df_seed)
        res = admin_client.post(f"/api/spreadsheet-workspaces/{ws_id}/materialize")
        assert res.status_code == 200, res.text
        assert res.json()["row_count"] == 0
        # Column metadata reflects the header.
        column_names = [c["name"] for c in res.json()["columns"]]
        assert column_names == ["name", "value"]

    def test_oversized_workbook_rejected(
        self,
        admin_client: TestClient,
        async_redis,
        db_session: Session,
        project: Project,
        monkeypatch,
    ) -> None:
        """Cap protects against accidentally landing 10M rows
        from a bloated spreadsheet via the materialize-back
        path. We monkeypatch the cap to 2 so the test stays
        fast."""
        import backend.core.workspace_materialization.spreadsheet as mod

        monkeypatch.setattr(mod, "MATERIALIZE_ROW_CAP", 2)
        df_seed = pd.DataFrame({"x": [1]})
        workbook = {
            "id": "wb",
            "sheetOrder": ["s1"],
            "sheets": {
                "s1": {
                    "id": "s1",
                    "name": "Sheet1",
                    "cellData": {
                        "0": {"0": {"v": "x"}},
                        "1": {"0": {"v": 1}},
                        "2": {"0": {"v": 2}},
                        "3": {"0": {"v": 3}},
                    },
                }
            },
        }
        ws_id, _ = self._bound_workspace(admin_client, db_session, project, workbook, df_seed)
        res = admin_client.post(f"/api/spreadsheet-workspaces/{ws_id}/materialize")
        assert res.status_code == 422
        assert "cap" in res.text.lower()
