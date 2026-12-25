"""Workspace materialization API tests."""

from __future__ import annotations

import uuid

import pandas as pd
import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.core.ingestion.partition_types import Chunk, Element, PartitionResult
from backend.core.tables.ingestion.core import create_table_from_dataframe
from backend.models.access.users import User
from backend.models.documents.documents import Document
from backend.models.documents.workspaces import DocumentWorkspace
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.spreadsheets import SpreadsheetWorkspace

pytestmark = pytest.mark.integration


def _partition_result() -> PartitionResult:
    return PartitionResult(
        elements=[
            Element(
                element_id="el-api-1",
                index=0,
                element_type="NarrativeText",
                text="Fractional CFO healthcare Chicago.",
                text_as_html=None,
                parent_element_id=None,
                section_path=[],
                page_number=None,
                metadata_json={},
            )
        ],
        chunks=[
            Chunk(
                text="Fractional CFO healthcare Chicago.",
                index=0,
                token_count=6,
                metadata_json={"chunking_strategy": "test"},
            )
        ],
        metadata_json={"structure_summary": {"elements": 1}},
    )


def test_document_workspace_materialize_endpoint_creates_document(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "backend.core.workspace_materialization.document_workspace.partition_workspace_text",
        lambda _text, _title: _partition_result(),
    )
    workspace = DocumentWorkspace(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Contacts memo",
        materialized_text="Fractional CFO healthcare Chicago.",
        created_by=admin_user.id,
    )
    db_session.add(workspace)
    db_session.commit()

    response = admin_client.post(
        f"/api/workspaces/document_workspace/{workspace.id}/materialize",
        json={
            "target_asset_kind": "document",
            "target_mode": "create_asset",
            "options": {"title": "Network memo"},
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["asset_kind"] == "document"
    assert body["target_mode"] == "create_asset"
    assert body["workspace_version_id"]
    document = db_session.get(Document, body["asset_id"])
    assert document is not None
    assert document.project_id == project.id
    assert document.title == "Network memo"
    assert document.chunk_count == 1


def test_document_workspace_materialize_rejects_overlong_title(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    workspace = DocumentWorkspace(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Contacts memo",
        materialized_text="Fractional CFO healthcare Chicago.",
        created_by=admin_user.id,
    )
    db_session.add(workspace)
    db_session.commit()

    response = admin_client.post(
        f"/api/workspaces/document_workspace/{workspace.id}/materialize",
        json={
            "target_asset_kind": "document",
            "target_mode": "create_asset",
            "options": {"title": "x" * 1025},
        },
    )

    assert response.status_code == 422
    assert response.json()["detail"] == "title must be 1024 characters or fewer"
    truncated_title = "x" * 1024
    assert (
        db_session.exec(select(Document).where(Document.title == truncated_title)).first() is None
    )


def test_spreadsheet_workspace_materialize_endpoint_commits_bound_datatable(
    admin_client: TestClient,
    async_redis,
    db_session: Session,
    project: Project,
) -> None:
    from backend.core.tables.duckdb import read_datatable_rows

    datatable = create_table_from_dataframe(
        session=db_session,
        project_id=project.id,
        display_name="bound_for_registry_materialize",
        df=pd.DataFrame({"name": ["alice"], "age": [30]}),
        source_filename="seed.csv",
    )
    workbook = {
        "id": "wb-1",
        "sheetOrder": ["s1"],
        "sheets": {
            "s1": {
                "id": "s1",
                "name": "Sheet1",
                "cellData": {
                    "0": {"0": {"v": "name"}, "1": {"v": "age"}},
                    "1": {"0": {"v": "alice"}, "1": {"v": 31}},
                    "2": {"0": {"v": "bob"}, "1": {"v": 25}},
                },
            }
        },
    }
    workspace = SpreadsheetWorkspace(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Bound sheet",
        data_source_kind="datatable",
        data_source_id=datatable.id,
        seeded_transaction_id=datatable.live_transaction_id,
        state_json=workbook,
    )
    db_session.add(workspace)
    db_session.commit()

    response = admin_client.post(
        f"/api/workspaces/spreadsheet/{workspace.id}/materialize",
        json={
            "target_asset_kind": "datatable",
            "target_mode": "commit_existing",
        },
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["asset_kind"] == "datatable"
    assert body["asset_id"] == str(datatable.id)
    assert body["target_mode"] == "commit_existing"
    assert body["transaction_id"]
    assert body["metadata"]["row_count"] == 2

    db_session.expire_all()
    updated = db_session.get(DataTable, uuid.UUID(body["asset_id"]))
    assert updated is not None
    assert updated.live_transaction_id == uuid.UUID(body["transaction_id"])
    rows = read_datatable_rows(db_session, updated)
    assert {row["name"]: row["age"] for row in rows.rows} == {
        "alice": 31,
        "bob": 25,
    }
