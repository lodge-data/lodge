"""A value's row can be walked back, row by row, to the spreadsheet cell it came from."""

from __future__ import annotations

import json
import uuid

import pandas as pd
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.core.tables.ingestion.column_schema import (
    INTERNAL_ROW_ID_COLUMN,
    INTERNAL_ROW_SOURCES_COLUMN,
    INTERNAL_SHEET_POSITION_COLUMN,
)
from backend.core.tables.ingestion.core import create_table_from_dataframe
from backend.core.tables.producers import UPLOAD_PRODUCER_KIND
from backend.core.tables.storage.tiered_read import read_rows
from backend.core.transforms.execution.sql import execute_sql_transform
from backend.models.connectors.configs import ConnectorConfig
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tenants.tenants import Tenant
from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.tests.unit.misc.sql_executor_test_helpers import seed_transform

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]

SPREADSHEET_ID = "1FakeSheetForTests_00000000000000000000000D"


@pytest.fixture(autouse=True)
def source_tenant(engine, project: Project, monkeypatch: pytest.MonkeyPatch) -> None:
    with Session(engine) as session:
        if session.get(Tenant, project.tenant_id) is None:
            session.add(Tenant(id=project.tenant_id, name="Origin test", slug="origin-test"))
            session.commit()
    monkeypatch.setattr(
        "backend.modules.metering.operation.get_control_session", lambda: Session(engine)
    )
    monkeypatch.setattr(
        "backend.modules.object_storage.capacity.get_control_session", lambda: Session(engine)
    )


@pytest.fixture(autouse=True)
def local_store(monkeypatch: pytest.MonkeyPatch, tmp_path) -> LocalFilesystemBackend:
    monkeypatch.setattr("backend.config.settings.new_table_storage_format", "native")
    store = LocalFilesystemBackend(tmp_path)
    monkeypatch.setattr("backend.modules.object_storage.factory.get_object_storage", lambda: store)
    return store


def _synced_sheet(session: Session, project: Project) -> DataTable:
    connector = ConnectorConfig(
        tenant_id=project.tenant_id,
        project_id=project.id,
        connector_type="google_drive",
        display_name="Client roster drive",
        credentials_encrypted="",
    )
    session.add(connector)
    session.flush()
    positions = [
        json.dumps({"row": row, "col": 1, "gid": 917}, separators=(",", ":")) for row in (2, 4)
    ]
    table = create_table_from_dataframe(
        session=session,
        project_id=project.id,
        display_name="Roster - Member Terms",
        df=pd.DataFrame(
            {
                "name": ["Soren Halvik", "Ann Lee"],
                "school": ["Northfield University", "Eastbrook"],
                INTERNAL_SHEET_POSITION_COLUMN: positions,
            }
        ),
        source_filename="Roster.xlsx#Member Terms",
    )
    table.connector_config_id = connector.id
    table.source_path = f"{SPREADSHEET_ID}#sheet=Member Terms"
    session.add(table)
    session.commit()
    return table


def _plain_table(session: Session, project: Project) -> DataTable:
    table = create_table_from_dataframe(
        session=session,
        project_id=project.id,
        display_name="Installments",
        df=pd.DataFrame(
            {"person": ["Soren Halvik", "Soren Halvik"], "due": ["2024-07-01", "2024-12-01"]}
        ),
        source_filename="installments.csv",
    )
    session.commit()
    return table


def test_a_joined_row_walks_back_to_the_sheet_cell(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    roster = _synced_sheet(db_session, project)
    installments = _plain_table(db_session, project)
    transform = seed_transform(
        db_session,
        project,
        display_name="Master installments",
        source_code=(
            "SELECT r.name, r.school, i.due FROM roster r JOIN installments i ON i.person = r.name"
        ),
        inputs=[
            {"kind": "datatable", "id": str(roster.id), "name": "roster"},
            {"kind": "datatable", "id": str(installments.id), "name": "installments"},
        ],
    )
    result = execute_sql_transform(db_session, transform)
    db_session.commit()
    output = db_session.get(DataTable, result.output_datatable_id)
    assert output is not None
    rows = read_rows(db_session, output, include_internal_columns=True).rows
    first = next(row for row in rows if row["due"] == "2024-07-01")
    assert INTERNAL_SHEET_POSITION_COLUMN not in first
    assert json.loads(first[INTERNAL_ROW_SOURCES_COLUMN])["n"] == 2

    origin = admin_client.get(
        f"/api/tables/{output.id}/row-origin",
        params={
            "row_id": first[INTERNAL_ROW_ID_COLUMN],
            "as_of_transaction": str(output.live_transaction_id),
        },
    )
    assert origin.status_code == 200, origin.text
    body = origin.json()
    assert body["found"] is True
    assert body["producer"].pop("last_run_at") is not None
    assert body["producer"] == {
        "kind": "transform",
        "id": str(transform.id),
        "name": "Master installments",
        "language": "sql",
    }
    assert body["sheet"] is None
    assert body["committed_at"] is not None
    assert body["is_current"] is True
    assert body["column_sources"] == {
        "name": [{"table_id": str(roster.id), "column": "name"}],
        "school": [{"table_id": str(roster.id), "column": "school"}],
        "due": [{"table_id": str(installments.id), "column": "due"}],
    }
    sources = body["sources"]
    assert sources["status"] == "recorded"
    assert sources["total"] == 2
    assert {item["table_name"] for item in sources["rows"]} == {
        "Roster - Member Terms",
        "Installments",
    }
    assert [
        (item["table_name"], item["contributed"], item["rows"]) for item in sources["inputs"]
    ] == [
        ("Roster - Member Terms", True, 1),
        ("Installments", True, 1),
    ]

    roster_ref = next(item for item in sources["rows"] if item["table_id"] == str(roster.id))
    assert roster_ref["transaction_id"] == str(roster.live_transaction_id)
    sheet_row = admin_client.get(
        f"/api/tables/{roster.id}/row-origin",
        params={"row_id": roster_ref["row_id"], "as_of_transaction": roster_ref["transaction_id"]},
    ).json()
    assert sheet_row["producer"]["kind"] == "connector"
    assert sheet_row["sources"]["status"] == "not_recorded"
    sheet = sheet_row["sheet"]
    assert sheet["file_name"] == "Roster.xlsx"
    assert sheet["tab"] == "Member Terms"
    assert sheet["row"] == 2
    assert sheet["tab_url"] == (
        f"https://docs.google.com/spreadsheets/d/{SPREADSHEET_ID}/edit#gid=917"
    )
    school = next(cell for cell in sheet_row["row"]["cells"] if cell["column"] == "school")
    assert school["value"] == "Northfield University"
    assert school["address"] == "B2"
    assert school["url"].endswith("#gid=917&range=B2")


def test_rows_without_recorded_sources_say_so(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    table = _plain_table(db_session, project)
    row_id = read_rows(db_session, table, include_internal_columns=True).rows[0][
        INTERNAL_ROW_ID_COLUMN
    ]

    body = admin_client.get(f"/api/tables/{table.id}/row-origin", params={"row_id": row_id}).json()

    assert body["found"] is True
    assert body["producer"] is None
    assert body["sources"]["status"] == "not_recorded"
    assert [cell["column"] for cell in body["row"]["cells"]] == ["person", "due"]
    assert all("address" not in cell for cell in body["row"]["cells"])


def test_an_uploaded_table_names_no_step_above_its_rows(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    table = _plain_table(db_session, project)
    table.producer_kind = UPLOAD_PRODUCER_KIND
    db_session.add(table)
    db_session.commit()
    row_id = read_rows(db_session, table, include_internal_columns=True).rows[0][
        INTERNAL_ROW_ID_COLUMN
    ]

    body = admin_client.get(f"/api/tables/{table.id}/row-origin", params={"row_id": row_id}).json()

    assert body["found"] is True
    # The trail reads "Uploaded table", not a pipeline step.
    assert body["producer"] is None


def test_the_row_must_be_named_exactly_once(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    table = _plain_table(db_session, project)
    url = f"/api/tables/{table.id}/row-origin"

    assert admin_client.get(url).status_code == 422
    assert admin_client.get(url, params={"row_id": "a", "row_key": "b"}).status_code == 422
    missing = admin_client.get(url, params={"row_id": str(uuid.uuid4())})
    assert missing.status_code == 200
    assert missing.json()["found"] is False


def test_outsiders_cannot_read_a_row_origin(
    user_client: TestClient, db_session: Session, project: Project
) -> None:
    table = _plain_table(db_session, project)

    response = user_client.get(f"/api/tables/{table.id}/row-origin", params={"row_id": "x"})

    assert response.status_code in {403, 404}


def test_old_snapshot_keeps_addresses_and_saved_time_after_schema_and_sync_change(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    from datetime import datetime, timezone

    from backend.models.file_asset import FileAsset

    table = _synced_sheet(db_session, project)
    old_tx = str(table.live_transaction_id)
    row_id = read_rows(db_session, table, include_internal_columns=True).rows[0][
        INTERNAL_ROW_ID_COLUMN
    ]
    before = admin_client.get(
        f"/api/tables/{table.id}/row-origin", params={"row_id": row_id}
    ).json()
    create_table_from_dataframe(
        session=db_session,
        project_id=project.id,
        display_name=table.display_name,
        df=pd.DataFrame({"school": ["Changed"], "name": ["New"]}),
        source_filename=table.source_filename,
        target_datatable_id=table.id,
    )
    connector = db_session.get(ConnectorConfig, table.connector_config_id)
    connector.last_sync_at = datetime(2026, 11, 12, 21, 53, tzinfo=timezone.utc)
    db_session.add(connector)
    db_session.add(
        FileAsset(
            project_id=project.id,
            tenant_id=project.tenant_id,
            name="Roster",
            filename="Roster.xlsx",
            blob_key="test/roster",
            extra_metadata={
                "source_id": SPREADSHEET_ID,
                "connector_config_id": str(connector.id),
                "structured_tables": [{"source_path": f"{SPREADSHEET_ID}#sheet=Renamed"}],
                "structured_tables_synced_at": "2026-11-12T21:52:00+00:00",
            },
        )
    )
    db_session.commit()
    after = admin_client.get(
        f"/api/tables/{table.id}/row-origin",
        params={
            "row_id": row_id,
            "as_of_transaction": old_tx,
        },
    ).json()
    assert after["is_current"] is False
    assert after["committed_at"] == before["committed_at"]
    assert [(cell["column"], cell["address"]) for cell in after["row"]["cells"]] == [
        ("name", "A2"),
        ("school", "B2"),
    ]
    assert after["sheet"]["in_latest_sync"] is False
    assert after["sheet"]["source_synced_at"] == "2026-11-12T21:52:00+00:00"
    assert after["sheet"]["connector"]["last_sync_at"].startswith("2026-11-12T21:53:00")

    from backend.core.transforms.errors import TransformExecutionError

    for named in (True, False):
        transform = seed_transform(
            db_session,
            project,
            display_name=f"Missing source {named}",
            source_code=f'SELECT name FROM "{"source" if named else table.pg_table_name}"',
            inputs=[{"kind": "datatable", "id": str(table.id), "name": "source"}] if named else [],
        )
        with pytest.raises(TransformExecutionError, match="absent from its source's latest sync"):
            execute_sql_transform(db_session, transform)

    from sqlmodel import select

    source_file = db_session.exec(select(FileAsset).where(FileAsset.project_id == project.id)).one()
    source_file.content_hash = "new-content"
    source_file.extra_metadata = {
        **source_file.extra_metadata,
        "structured_tables": [{"source_path": table.source_path}],
        "structured_tables_content_hash": "previous-content",
    }
    db_session.add(source_file)
    db_session.commit()
    pending = admin_client.get(
        f"/api/tables/{table.id}/row-origin", params={"row_id": row_id, "as_of_transaction": old_tx}
    ).json()
    assert pending["sheet"]["extraction_complete"] is False
    with pytest.raises(TransformExecutionError, match="awaiting successful extraction"):
        execute_sql_transform(db_session, transform)


def test_column_evidence_persists_and_explicit_cells_stay_pinned(
    admin_client: TestClient, db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend.models.tables.transactions import DataTableTransaction

    source = _synced_sheet(db_session, project)
    source_row = read_rows(db_session, source, include_internal_columns=True).rows[0]
    evidence = {
        "cells": {
            "label": [
                {
                    "kind": "datatable",
                    "id": str(source.id),
                    "locator": {
                        "cell": {"row_key": source_row[INTERNAL_ROW_ID_COLUMN], "column": "name"},
                    },
                }
            ]
        }
    }
    transform = seed_transform(
        db_session,
        project,
        display_name="Label with evidence",
        source_code=(
            f"SELECT upper(name) AS label, '{json.dumps(evidence)}' "
            "AS __lodge_lineage FROM source LIMIT 1"
        ),
        inputs=[{"kind": "datatable", "id": str(source.id), "name": "source"}],
    )
    output = execute_sql_transform(db_session, transform)
    db_session.commit()
    table = db_session.get(DataTable, output.output_datatable_id)
    tx = db_session.get(DataTableTransaction, table.live_transaction_id)
    assert next(column for column in tx.schema_snapshot if column["name"] == "label")[
        "source_columns"
    ] == [
        {"table_id": str(source.id), "column": "name"},
    ]
    row = read_rows(db_session, table, include_internal_columns=True).rows[0]
    url = f"/api/tables/{table.id}/row-origin"
    body = admin_client.get(url, params={"row_id": row[INTERNAL_ROW_ID_COLUMN]}).json()
    assert body["column_sources"]["label"] == [
        {
            "table_id": str(source.id),
            "column": "name",
            "row_id": source_row[INTERNAL_ROW_ID_COLUMN],
            "transaction_id": str(source.live_transaction_id),
        }
    ]
    monkeypatch.setattr("backend.core.tables.row_origin.hidden_ids", lambda *_: {source.id})
    withheld = admin_client.get(url, params={"row_id": row[INTERNAL_ROW_ID_COLUMN]}).json()
    assert withheld["column_sources"] == {"label": []}
    assert str(source.id) not in json.dumps(withheld["sources"])


def test_a_branch_transform_is_not_presented_as_the_main_table_producer(
    admin_client, db_session, project
):
    from backend.models.project_branches import ProjectBranch

    table = _plain_table(db_session, project)
    branch = ProjectBranch(project_id=project.id, tenant_id=project.tenant_id, name="Draft")
    db_session.add(branch)
    db_session.flush()
    db_session.commit()
    table_id = table.id
    row = read_rows(db_session, table, include_internal_columns=True).rows[0]
    from backend.core.ontology.branch_scope import selected_branch_scope
    from backend.tests.support.branch_worker import branch_worker_scope

    with selected_branch_scope(branch.id), branch_worker_scope(db_session):
        transform = seed_transform(
            db_session, project, display_name="Draft transform", source_code="SELECT 1", inputs=[]
        )
        transform.output_asset_id = table_id
        transform.output_asset_kind = "datatable"
        db_session.add(transform)
        db_session.commit()
    result = admin_client.get(
        f"/api/tables/{table_id}/row-origin", params={"row_id": row[INTERNAL_ROW_ID_COLUMN]}
    )
    assert result.status_code == 200
    assert result.json()["producer"] is None


def _downloaded_table(
    session: Session, project: Project, *, dataset_url: str, positions: list[str] | None
) -> DataTable:
    connector = ConnectorConfig(
        tenant_id=project.tenant_id,
        project_id=project.id,
        connector_type="http_dataset",
        display_name="BTS On-Time Performance",
        credentials_encrypted="",
        config_json={"dataset_url": dataset_url},
    )
    session.add(connector)
    session.flush()
    source_path = "http_dataset:" + "a" * 64
    columns: dict[str, list[str]] = {"carrier": ["WN", "DL"], "flight": ["1234", "88"]}
    if positions is not None:
        columns[INTERNAL_SHEET_POSITION_COLUMN] = positions
    table = create_table_from_dataframe(
        session=session,
        project_id=project.id,
        display_name="BTS legs",
        df=pd.DataFrame(columns),
        source_filename=source_path,
    )
    table.connector_config_id = connector.id
    table.source_path = source_path
    session.add(table)
    session.commit()
    return table


def _first_sheet(admin_client: TestClient, session: Session, table: DataTable) -> dict:
    row_id = read_rows(session, table, include_internal_columns=True).rows[0][
        INTERNAL_ROW_ID_COLUMN
    ]
    body = admin_client.get(f"/api/tables/{table.id}/row-origin", params={"row_id": row_id})
    assert body.status_code == 200, body.text
    return body.json()["sheet"]


def test_a_downloaded_csv_row_names_its_file_row_and_address(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    positions = [
        json.dumps({"row": row, "col": 1, "file": "On_Time_2026_8.csv"}, separators=(",", ":"))
        for row in (21245, 21246)
    ]
    table = _downloaded_table(
        db_session,
        project,
        dataset_url="https://user:pw@transtats.bts.gov/PREZIP/On_Time_2026_8.zip?key=secret#x",
        positions=positions,
    )

    sheet = _first_sheet(admin_client, db_session, table)

    assert sheet["file_name"] == "On_Time_2026_8.csv"
    assert sheet["row"] == 21245
    assert sheet["connector"]["type"] == "http_dataset"
    # Neither the query nor the userinfo is ever shown.
    assert sheet["file_url"] == "https://transtats.bts.gov/PREZIP/On_Time_2026_8.zip"
    assert sheet["tab_url"] is None


def test_a_downloaded_row_synced_before_positions_is_named_by_its_address(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    table = _downloaded_table(
        db_session,
        project,
        dataset_url="https://transtats.bts.gov/PREZIP/On_Time_2026_8.zip",
        positions=None,
    )

    sheet = _first_sheet(admin_client, db_session, table)

    assert sheet["file_name"] == "On_Time_2026_8.zip"
    assert sheet["row"] is None
    assert sheet["position_recorded"] is False


def test_a_dated_download_address_names_the_connector_and_links_nothing(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    table = _downloaded_table(
        db_session,
        project,
        dataset_url="https://example.com/lmp/{date:%Y%m%d}_da.csv",
        positions=None,
    )

    sheet = _first_sheet(admin_client, db_session, table)

    assert sheet["file_name"] == "BTS On-Time Performance"
    assert sheet["file_url"] is None


def test_a_reader_who_cannot_open_the_connector_is_not_shown_its_address(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def hidden(*_args, **_kwargs) -> None:
        raise HTTPException(status_code=404, detail="Connector not found")

    monkeypatch.setattr("backend.api.tables.row_origin.require_connection_visible", hidden)
    table = _downloaded_table(
        db_session,
        project,
        dataset_url="https://transtats.bts.gov/PREZIP/On_Time_2026_8.zip",
        positions=None,
    )

    sheet = _first_sheet(admin_client, db_session, table)

    assert sheet["file_url"] is None
    assert sheet["file_name"] == "BTS On-Time Performance"
