"""Spreadsheet workspace API tests."""

# ruff: noqa: F403,F405

from __future__ import annotations

import builtins

from sqlalchemy import create_engine, text

import backend.core.tables.iceberg as iceberg_pkg
from backend.config import Settings
from backend.config import settings as global_settings
from backend.core.tables.iceberg import get_catalog
from backend.models.tables.data_tables import STORAGE_FORMAT_ICEBERG
from backend.tests.api.tabular.spreadsheet_workspace_helpers import *  # noqa: F403

_CATALOG_SCHEMA = "spreadsheet_workspace_create_iceberg_test"
DEFAULT_TENANT_ID = uuid.UUID("00000000-0000-4000-8000-000000000001")


def _tenant_scope_project(db_session: Session, project: Project) -> Project:
    project.tenant_id = DEFAULT_TENANT_ID
    db_session.add(project)
    db_session.commit()
    db_session.refresh(project)
    return project


@pytest.fixture
def iceberg_catalog(database_url: str, tmp_path, monkeypatch):
    cfg = Settings(
        iceberg_enabled=True,
        object_storage_backend="local",
        object_storage_local_root=str(tmp_path / "objstore"),
        iceberg_warehouse_prefix="iceberg",
        iceberg_catalog_schema=_CATALOG_SCHEMA,
        iceberg_catalog_name="lodge_test",
        database_url=database_url,
    )
    catalog = get_catalog(cfg)
    monkeypatch.setattr(iceberg_pkg, "get_catalog", lambda *a, **k: catalog)
    yield catalog
    sync = database_url.replace("+asyncpg", "")
    engine = create_engine(sync)
    try:
        with engine.begin() as conn:
            conn.execute(text(f'DROP SCHEMA IF EXISTS "{_CATALOG_SCHEMA}" CASCADE'))
    finally:
        engine.dispose()


class TestSpreadsheetWorkspaceCreate:
    def test_blank_workspace(
        self,
        admin_client: TestClient,
        async_redis,
        project: Project,
    ) -> None:
        res = admin_client.post(
            "/api/spreadsheet-workspaces",
            json={
                "project_id": str(project.id),
                "name": "My sheet",
                "data_source_kind": "blank",
            },
        )
        assert res.status_code == 201, res.text
        body = res.json()
        assert body["name"] == "My sheet"
        assert body["data_source_kind"] == "blank"
        assert body["data_source_id"] is None
        sheet = body["state_json"]["sheets"]["sheet1"]
        assert sheet["rowCount"] == DEFAULT_WORKSHEET_ROW_COUNT
        assert sheet["columnCount"] == DEFAULT_WORKSHEET_COLUMN_COUNT
        assert sheet["cellData"] == {}

    def test_large_datatable_seed_uses_complete_server_backed_view(
        self,
        admin_client: TestClient,
        async_redis,
        db_session: Session,
        project: Project,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        project = _tenant_scope_project(db_session, project)
        dt = create_table_from_dataframe(
            session=db_session,
            project_id=project.id,
            display_name="wide-source",
            df=pd.DataFrame(
                {
                    "name": ["alice", "bob", "carol"],
                    "evidence": ["x" * 500, "y" * 500, "z" * 500],
                }
            ),
            source_filename="wide-source.csv",
        )
        monkeypatch.setattr(
            "backend.api.spreadsheet_workspace.helpers._MAX_STATE_JSON_BYTES",
            512,
        )

        res = admin_client.post(
            "/api/spreadsheet-workspaces",
            json={
                "project_id": str(project.id),
                "name": "Large bound",
                "data_source_kind": "datatable",
                "data_source_id": str(dt.id),
            },
        )

        assert res.status_code == 201, res.text
        state = res.json()["state_json"]
        assert state["custom"]["lodge"] == {
            "data_table_id": str(dt.id),
            "row_ids": [],
            "view_mode": "server_backed",
            "total_rows": 3,
            "columns": ["name", "evidence"],
        }
        sheet = next(iter(state["sheets"].values()))
        assert sheet["cellData"] == {}

        preview = admin_client.get(f"/api/tables/{dt.id}/preview", params={"limit": 2, "offset": 1})
        assert preview.status_code == 200, preview.text
        assert [row["name"] for row in preview.json()["rows"]] == ["bob", "carol"]

    def test_datatable_over_editable_row_cap_is_server_backed(
        self,
        admin_client: TestClient,
        async_redis,
        db_session: Session,
        project: Project,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        project = _tenant_scope_project(db_session, project)
        dt = create_table_from_dataframe(
            session=db_session,
            project_id=project.id,
            display_name="long-source",
            df=pd.DataFrame({"value": [1, 2, 3]}),
            source_filename="long-source.csv",
        )
        monkeypatch.setattr(
            "backend.api.spreadsheet_workspace.helpers._SEED_ROW_CAP",
            2,
        )

        res = admin_client.post(
            "/api/spreadsheet-workspaces",
            json={
                "project_id": str(project.id),
                "name": "Long bound",
                "data_source_kind": "datatable",
                "data_source_id": str(dt.id),
            },
        )

        assert res.status_code == 201, res.text
        assert res.json()["state_json"]["custom"]["lodge"]["view_mode"] == "server_backed"

    def test_blank_rejects_data_source_id(
        self,
        admin_client: TestClient,
        async_redis,
        project: Project,
    ) -> None:
        res = admin_client.post(
            "/api/spreadsheet-workspaces",
            json={
                "project_id": str(project.id),
                "name": "Bad",
                "data_source_kind": "blank",
                "data_source_id": str(uuid.uuid4()),
            },
        )
        assert res.status_code == 422

    def test_datatable_requires_data_source_id(
        self,
        admin_client: TestClient,
        async_redis,
        project: Project,
    ) -> None:
        res = admin_client.post(
            "/api/spreadsheet-workspaces",
            json={
                "project_id": str(project.id),
                "name": "No DT",
                "data_source_kind": "datatable",
            },
        )
        assert res.status_code == 422

    def test_unknown_data_source_kind_rejected(
        self,
        admin_client: TestClient,
        async_redis,
        project: Project,
    ) -> None:
        res = admin_client.post(
            "/api/spreadsheet-workspaces",
            json={
                "project_id": str(project.id),
                "name": "x",
                "data_source_kind": "carrier_pigeon",
            },
        )
        assert res.status_code == 422

    def test_cross_project_datatable_rejected(
        self,
        admin_client: TestClient,
        async_redis,
        db_session: Session,
        project: Project,
    ) -> None:
        # Build a DataTable in a different project; using the
        # current project's spreadsheet POST against it must 404,
        # not 403 — same posture as the network workspace family.
        from backend.models.projects.projects import Project as _Project

        other_project = _Project(
            id=uuid.uuid4(),
            name="Other",
            description="",
            owner_id=project.owner_id,
        )
        db_session.add(other_project)
        db_session.commit()
        df = pd.DataFrame({"x": [1, 2]})
        dt = create_table_from_dataframe(
            session=db_session,
            project_id=other_project.id,
            display_name="other_dt",
            df=df,
            source_filename="other.csv",
        )
        res = admin_client.post(
            "/api/spreadsheet-workspaces",
            json={
                "project_id": str(project.id),
                "name": "Cross",
                "data_source_kind": "datatable",
                "data_source_id": str(dt.id),
            },
        )
        assert res.status_code == 404

    def test_datatable_seed_populates_state(
        self,
        admin_client: TestClient,
        async_redis,
        db_session: Session,
        project: Project,
    ) -> None:
        project = _tenant_scope_project(db_session, project)
        df = pd.DataFrame({"name": ["alice", "bob"], "age": [30, 25]})
        dt = create_table_from_dataframe(
            session=db_session,
            project_id=project.id,
            display_name="seeded",
            df=df,
            source_filename="seeded.csv",
        )

        res = admin_client.post(
            "/api/spreadsheet-workspaces",
            json={
                "project_id": str(project.id),
                "name": "Bound",
                "data_source_kind": "datatable",
                "data_source_id": str(dt.id),
            },
        )
        assert res.status_code == 201, res.text
        state = res.json()["state_json"]
        # Univer ``IWorkbookData``-shaped output: one sheet, header
        # row in row 0, data rows starting at row 1.
        assert "sheets" in state
        sheet = next(iter(state["sheets"].values()))
        cell0 = sheet["cellData"]["0"]
        assert {cell0[k]["v"] for k in cell0} == {"name", "age"}
        assert sheet["cellData"]["1"]["0"]["v"] == "alice"
        assert sheet["cellData"]["2"]["0"]["v"] == "bob"
        assert sheet["rowCount"] == DEFAULT_WORKSHEET_ROW_COUNT
        assert sheet["columnCount"] == DEFAULT_WORKSHEET_COLUMN_COUNT

    def test_datatable_seed_serializes_timestamps_and_missing_values(
        self,
        admin_client: TestClient,
        async_redis,
        db_session: Session,
        project: Project,
    ) -> None:
        """Live telemetry tables carry nanosecond timestamps; seeding must
        write them as ISO text instead of failing to JSON-encode them."""
        project = _tenant_scope_project(db_session, project)
        df = pd.DataFrame(
            {
                "machine": ["SL-1", "RC-1"],
                "reported_at": pd.to_datetime(
                    ["2026-10-19T17:13:11.123456789Z", "2026-10-19T17:13:12.000000000Z"],
                    format="ISO8601",
                ),
                "speed_m_min": [62.0, float("nan")],
            }
        )
        dt = create_table_from_dataframe(
            session=db_session,
            project_id=project.id,
            display_name="machine readings",
            df=df,
            source_filename="machine-readings.csv",
        )

        res = admin_client.post(
            "/api/spreadsheet-workspaces",
            json={
                "project_id": str(project.id),
                "name": "Readings",
                "data_source_kind": "datatable",
                "data_source_id": str(dt.id),
            },
        )
        assert res.status_code == 201, res.text
        sheet = next(iter(res.json()["state_json"]["sheets"].values()))
        header = {cell["v"]: int(col) for col, cell in sheet["cellData"]["0"].items()}
        first, second = sheet["cellData"]["1"], sheet["cellData"]["2"]
        reported_at = first[str(header["reported_at"])]["v"]
        assert isinstance(reported_at, str)
        assert reported_at.startswith("2026-10-19T17:13:11")
        assert first[str(header["speed_m_min"])]["v"] == 62.0
        assert second[str(header["speed_m_min"])]["v"] is None

    def test_datatable_seed_includes_row_ids_for_cross_filter(
        self,
        admin_client: TestClient,
        async_redis,
        db_session: Session,
        project: Project,
    ) -> None:
        project = _tenant_scope_project(db_session, project)
        # The spreadsheet seeded from a DataTable must
        # surface per-row ``__row_id`` values in
        # ``state.custom.lodge.row_ids`` so the spreadsheet UI can
        # map a cell selection back to row identifiers for the
        # cross-workspace filter channel. ``data_table_id`` is
        # also stashed so peer cross-filter consumers can match
        # entries pointing at the same table.
        df = pd.DataFrame({"name": ["alice", "bob", "carol"]})
        dt = create_table_from_dataframe(
            session=db_session,
            project_id=project.id,
            display_name="row-id-seed",
            df=df,
            source_filename="row-id-seed.csv",
        )

        res = admin_client.post(
            "/api/spreadsheet-workspaces",
            json={
                "project_id": str(project.id),
                "name": "Bound",
                "data_source_kind": "datatable",
                "data_source_id": str(dt.id),
            },
        )
        assert res.status_code == 201, res.text
        state = res.json()["state_json"]
        custom = state.get("custom", {}).get("lodge", {})
        assert custom.get("data_table_id") == str(dt.id)
        row_ids = custom.get("row_ids", [])
        assert len(row_ids) == 3
        # Each row_id is a UUID4 string (the ingest behavior).
        for rid in row_ids:
            assert isinstance(rid, str)
            assert len(rid) == 36  # uuid4 form
        assert len(set(row_ids)) == 3  # all distinct

    def test_iceberg_datatable_seed_does_not_require_duckdb(
        self,
        admin_client: TestClient,
        async_redis,
        db_session: Session,
        project: Project,
        iceberg_catalog,
        monkeypatch,
    ) -> None:
        project = _tenant_scope_project(db_session, project)
        monkeypatch.setattr(global_settings, "iceberg_enabled", True)
        monkeypatch.setattr(global_settings, "new_table_storage_format", "iceberg")
        dt = create_table_from_dataframe(
            session=db_session,
            project_id=project.id,
            display_name="iceberg-seed",
            df=pd.DataFrame({"symbol": ["BTC", "SOL"], "price": [101.0, 22.5]}),
            source_filename="iceberg-seed.csv",
        )
        assert dt.storage_format == STORAGE_FORMAT_ICEBERG

        real_import = builtins.__import__

        def reject_duckdb_import(name, *args, **kwargs):
            if name == "duckdb":
                raise ModuleNotFoundError("No module named 'duckdb'")
            return real_import(name, *args, **kwargs)

        monkeypatch.setattr(builtins, "__import__", reject_duckdb_import)
        res = admin_client.post(
            "/api/spreadsheet-workspaces",
            json={
                "project_id": str(project.id),
                "name": "Iceberg bound",
                "data_source_kind": "datatable",
                "data_source_id": str(dt.id),
            },
        )

        assert res.status_code == 201, res.text
        state = res.json()["state_json"]
        sheet = next(iter(state["sheets"].values()))
        header = sheet["cellData"]["0"]
        assert {header[k]["v"] for k in header} == {"symbol", "price"}
        assert sheet["cellData"]["1"]["0"]["v"] == "BTC"
        assert sheet["cellData"]["2"]["0"]["v"] == "SOL"

    def test_blank_workspace_has_no_lodge_row_ids(
        self,
        admin_client: TestClient,
        async_redis,
        project: Project,
    ) -> None:
        # Workspaces not bound to a DataTable don't get a row_ids
        # map -- there's no source to read from. Cross-filter
        # publishers must gate on the ``data_table_id`` presence.
        res = admin_client.post(
            "/api/spreadsheet-workspaces",
            json={
                "project_id": str(project.id),
                "name": "Blank",
                "data_source_kind": "blank",
            },
        )
        assert res.status_code == 201, res.text
        state = res.json()["state_json"]
        # ``custom`` may be absent entirely, or present without the
        # lodge slot. Either is fine -- the consumer null-checks.
        assert state.get("custom", {}).get("lodge", {}).get("data_table_id") is None

    def test_document_source_seed_populates_workbook_and_lineage(
        self,
        admin_client: TestClient,
        async_redis,
        db_session: Session,
        project: Project,
        tmp_path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        project = _tenant_scope_project(db_session, project)
        backend = LocalFilesystemBackend(tmp_path)
        doc = Document(
            project_id=project.id,
            title="Budget.xlsx",
            source_path="drive/budget",
            mime_type=_XLSX_MIME,
            kind="structured",
            processing_status="complete",
            original_blob_key=f"documents/{project.id}/{uuid.uuid4()}.bin",
        )
        db_session.add(doc)
        db_session.commit()
        backend.put(doc.original_blob_key, _workbook_bytes(), content_type=_XLSX_MIME)
        monkeypatch.setattr(
            "backend.api.spreadsheet_workspace.get_object_storage",
            lambda: backend,
        )

        res = admin_client.post(
            "/api/spreadsheet-workspaces",
            json={
                "project_id": str(project.id),
                "name": "Budget workspace",
                "data_source_kind": "document",
                "source_document_id": str(doc.id),
            },
        )

        assert res.status_code == 201, res.text
        body = res.json()
        assert body["data_source_kind"] == "document"
        assert body["data_source_id"] is None
        assert body["source_document_id"] == str(doc.id)
        state = body["state_json"]
        assert state["sheetOrder"] == ["sheet1", "sheet2"]
        assert state["sheets"]["sheet1"]["name"] == "Budget"
        assert state["sheets"]["sheet1"]["cellData"]["1"]["0"]["v"] == "Alpha"
        assert state["sheets"]["sheet1"]["cellData"]["1"]["1"]["v"] == 42

        ws_id = uuid.UUID(body["id"])
        edges = list(
            db_session.scalars(
                select(AssetEdge).where(
                    AssetEdge.upstream_id == doc.id,
                    AssetEdge.downstream_id == ws_id,
                )
            ).all()
        )
        assert len(edges) == 1
        assert edges[0].upstream_kind == AssetKind.DOCUMENT.value
        assert edges[0].downstream_kind == AssetKind.SPREADSHEET_WORKSPACE.value
        assert edges[0].edge_type == "edited_from"
        assert edges[0].tenant_id == project.tenant_id
        assert edges[0].locator is None
        assert edges[0].downstream_locator is None
        assert edges[0].edge_metadata["mode"] == "source_workbook_workspace"
        envelope = edges[0].edge_metadata["provenance_envelope"]
        assert envelope["input_assets"] == [{"kind": AssetKind.DOCUMENT.value, "id": str(doc.id)}]
        assert envelope["output_assets"] == [
            {"kind": AssetKind.SPREADSHEET_WORKSPACE.value, "id": str(ws_id)}
        ]

        lineage = admin_client.get(
            f"/api/assets/{AssetKind.SPREADSHEET_WORKSPACE.value}/{ws_id}/lineage",
            params={"direction": "upstream", "depth": 1},
        )
        assert lineage.status_code == 200, lineage.text
        assert {(node["kind"], node["id"]) for node in lineage.json()["nodes"]} == {
            (AssetKind.SPREADSHEET_WORKSPACE.value, str(ws_id)),
            (AssetKind.DOCUMENT.value, str(doc.id)),
        }

        listed = admin_client.get(
            f"/api/spreadsheet-workspaces?project_id={project.id}&source_document_id={doc.id}"
        )
        assert listed.status_code == 200
        assert [row["id"] for row in listed.json()] == [body["id"]]

    def test_document_source_rejects_missing_blob(
        self,
        admin_client: TestClient,
        async_redis,
        db_session: Session,
        project: Project,
    ) -> None:
        doc = Document(
            project_id=project.id,
            title="Missing.xlsx",
            source_path="drive/missing",
            mime_type=_XLSX_MIME,
            kind="structured",
            processing_status="complete",
        )
        db_session.add(doc)
        db_session.commit()

        res = admin_client.post(
            "/api/spreadsheet-workspaces",
            json={
                "project_id": str(project.id),
                "name": "Missing",
                "data_source_kind": "document",
                "source_document_id": str(doc.id),
            },
        )
        assert res.status_code == 404

    def test_document_source_rejects_missing_blob_object(
        self,
        admin_client: TestClient,
        async_redis,
        db_session: Session,
        project: Project,
        tmp_path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        backend = LocalFilesystemBackend(tmp_path)
        monkeypatch.setattr(
            "backend.api.spreadsheet_workspace.get_object_storage",
            lambda: backend,
        )
        doc = Document(
            project_id=project.id,
            title="MissingObject.xlsx",
            source_path="drive/missing-object",
            mime_type=_XLSX_MIME,
            kind="structured",
            processing_status="complete",
            original_blob_key=f"documents/{project.id}/{uuid.uuid4()}.bin",
        )
        db_session.add(doc)
        db_session.commit()

        res = admin_client.post(
            "/api/spreadsheet-workspaces",
            json={
                "project_id": str(project.id),
                "name": "Missing Object",
                "data_source_kind": "document",
                "source_document_id": str(doc.id),
            },
        )
        assert res.status_code == 404

    def test_document_source_rejects_oversized_blob(
        self,
        admin_client: TestClient,
        async_redis,
        db_session: Session,
        project: Project,
        tmp_path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        import backend.api.spreadsheet_workspace as spreadsheet_workspace_api

        backend = LocalFilesystemBackend(tmp_path)
        monkeypatch.setattr(
            "backend.api.spreadsheet_workspace.get_object_storage",
            lambda: backend,
        )
        monkeypatch.setattr(spreadsheet_workspace_api.settings, "max_upload_bytes", 5)
        doc = Document(
            project_id=project.id,
            title="Large.xlsx",
            source_path="drive/large",
            mime_type=_XLSX_MIME,
            kind="structured",
            processing_status="complete",
            original_blob_key=f"documents/{project.id}/{uuid.uuid4()}.bin",
        )
        db_session.add(doc)
        db_session.commit()
        backend.put(doc.original_blob_key, _workbook_bytes(), content_type=_XLSX_MIME)

        res = admin_client.post(
            "/api/spreadsheet-workspaces",
            json={
                "project_id": str(project.id),
                "name": "Large",
                "data_source_kind": "document",
                "source_document_id": str(doc.id),
            },
        )
        assert res.status_code == 413

    def test_document_source_rejects_unsupported_mime(
        self,
        admin_client: TestClient,
        async_redis,
        db_session: Session,
        project: Project,
    ) -> None:
        doc = Document(
            project_id=project.id,
            title="Notes.txt",
            source_path="drive/notes",
            mime_type="text/plain",
            kind="text",
            processing_status="complete",
            original_blob_key=f"documents/{project.id}/{uuid.uuid4()}.bin",
        )
        db_session.add(doc)
        db_session.commit()

        res = admin_client.post(
            "/api/spreadsheet-workspaces",
            json={
                "project_id": str(project.id),
                "name": "Notes",
                "data_source_kind": "document",
                "source_document_id": str(doc.id),
            },
        )
        assert res.status_code == 422

    def test_cross_project_source_document_rejected(
        self,
        admin_client: TestClient,
        async_redis,
        db_session: Session,
        project: Project,
    ) -> None:
        other_project = Project(
            id=uuid.uuid4(),
            name="Other",
            description="",
            owner_id=project.owner_id,
        )
        db_session.add(other_project)
        db_session.commit()
        doc = Document(
            project_id=other_project.id,
            title="Other.xlsx",
            source_path="drive/other",
            mime_type=_XLSX_MIME,
            kind="structured",
            processing_status="complete",
            original_blob_key=f"documents/{other_project.id}/{uuid.uuid4()}.bin",
        )
        db_session.add(doc)
        db_session.commit()

        res = admin_client.post(
            "/api/spreadsheet-workspaces",
            json={
                "project_id": str(project.id),
                "name": "Cross",
                "data_source_kind": "document",
                "source_document_id": str(doc.id),
            },
        )
        assert res.status_code == 404
