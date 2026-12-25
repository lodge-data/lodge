"""Tests for Google Sheets sanitized tab resolution and spilled array-formula guards."""

from __future__ import annotations

import io
import json
import uuid
from types import SimpleNamespace
from typing import Any

import pytest
from openpyxl import Workbook

from backend.core.connectors.providers.google_drive.metadata import GOOGLE_SHEET_MIME
from backend.core.connectors.providers.google_drive.sheet_tabs import SheetTab
from backend.core.connectors.providers.google_drive.sheets_cells import write_positional
from backend.core.connectors.providers.google_drive.sheets_writeback import (
    SHEETS_SCOPE,
    GoogleSheetsWriter,
    _entered,
)
from backend.core.connectors.writers import ConnectorWriteError
from backend.core.ingestion.sheet_positions import (
    sheet_tabs,
    with_sheet_positions,
    workbook_sheet_rows,
)
from backend.core.ingestion.structured_tables import parse_file_tables
from backend.core.tables.ingestion.column_schema import (
    INTERNAL_ROW_ID_COLUMN,
    INTERNAL_SHEET_POSITION_COLUMN,
)
from backend.core.tables.row_origin import sheet_location
from backend.models.connectors.configs import ConnectorConfig
from backend.models.tables.data_tables import DataTable
from backend.modules.ontology.source_writeback.address_sheets import SheetsAddresser
from backend.modules.ontology.source_writeback.addressing import CellWrite
from backend.modules.ontology.source_writeback.cells import SourceCell
from backend.tests.support.connector_writer_fakes import Reply, stub_connection

MODULE = "backend.core.connectors.providers.google_drive.sheets_writeback"
SHEET = "/v4/spreadsheets/roster-1"
BATCH = "/v4/spreadsheets/roster-1:batchUpdate"
DATE_FORMAT = {"numberFormat": {"type": "DATE", "pattern": 'mmmm" "d", "yyyy'}}


def _workbook_with_tabs(specs: list[tuple[str, list[list[Any]]]]) -> bytes:
    book = Workbook()
    for idx, (title, rows) in enumerate(specs):
        sheet = book.active if idx == 0 else book.create_sheet()
        sheet.title = title
        for row in rows:
            sheet.append(row)
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def test_sanitized_apostrophe_tab_records_gid_zero_and_real_title() -> None:
    data = _workbook_with_tabs(
        [
            ("West-26 Rooms", [["Name", "Closed"], ["Nole Vanson", "2024-02-14"]]),
            ("Acme Choir Members", [["Name", "Closed"], ["Nole Vanson", "2024-02-14"]]),
        ]
    )
    rows = workbook_sheet_rows(data)
    parsed = {table.sheet_name: table.dataframe for table in parse_file_tables(data, "roster.xlsx")}
    live_tabs = [
        SheetTab(title="West'-26 Rooms", sheet_id=0),
        SheetTab(title="Acme Choir Members", sheet_id=123456789),
    ]

    master_df = with_sheet_positions(parsed["West-26 Rooms"], "West-26 Rooms", rows, live_tabs)
    bball_df = with_sheet_positions(
        parsed["Acme Choir Members"], "Acme Choir Members", rows, live_tabs
    )

    assert json.loads(master_df[INTERNAL_SHEET_POSITION_COLUMN].iloc[0]) == {
        "row": 2,
        "col": 1,
        "gid": 0,
        "tab": "West'-26 Rooms",
    }
    # Tabs whose title matches the exported .xlsx name keep the compact payload.
    assert json.loads(bball_df[INTERNAL_SHEET_POSITION_COLUMN].iloc[0]) == {
        "row": 2,
        "col": 1,
        "gid": 123456789,
    }


def test_index_fallback_resolves_truncated_or_rewritten_tab_title_when_counts_match() -> None:
    data = _workbook_with_tabs(
        [
            ("Summary_2026_Q1", [["Name"], ["Ann"]]),
            ("Long Tab Name Truncated Here 1", [["Name"], ["Bob"]]),
        ]
    )
    rows = workbook_sheet_rows(data)
    parsed = {table.sheet_name: table.dataframe for table in parse_file_tables(data, "book.xlsx")}
    live_tabs = [
        SheetTab(title="Summary: 2026 / Q1", sheet_id=10),
        SheetTab(title="Long Tab Name Truncated Here Because Excel Caps At 31", sheet_id=20),
    ]

    first_df = with_sheet_positions(parsed["Summary_2026_Q1"], "Summary_2026_Q1", rows, live_tabs)
    second_df = with_sheet_positions(
        parsed["Long Tab Name Truncated Here 1"], "Long Tab Name Truncated Here 1", rows, live_tabs
    )

    assert json.loads(first_df[INTERNAL_SHEET_POSITION_COLUMN].iloc[0]) == {
        "row": 2,
        "col": 1,
        "gid": 10,
        "tab": "Summary: 2026 / Q1",
    }
    assert json.loads(second_df[INTERNAL_SHEET_POSITION_COLUMN].iloc[0]) == {
        "row": 2,
        "col": 1,
        "gid": 20,
        "tab": "Long Tab Name Truncated Here Because Excel Caps At 31",
    }


def test_ambiguous_tab_mismatch_with_different_sheet_counts_does_not_guess() -> None:
    data = _workbook_with_tabs([("Renamed Tab", [["Name"], ["Ann"]])])
    rows = workbook_sheet_rows(data)
    parsed = {table.sheet_name: table.dataframe for table in parse_file_tables(data, "book.xlsx")}
    live_tabs = [
        SheetTab(title="Tab A", sheet_id=10),
        SheetTab(title="Tab B", sheet_id=20),
    ]

    df = with_sheet_positions(parsed["Renamed Tab"], "Renamed Tab", rows, live_tabs)
    assert json.loads(df[INTERNAL_SHEET_POSITION_COLUMN].iloc[0]) == {
        "row": 2,
        "col": 1,
        "gid": None,
    }


@pytest.mark.asyncio
async def test_sheet_tabs_supports_new_and_legacy_provider_methods() -> None:
    file_info = SimpleNamespace(path="file-1", provider_mime_type=GOOGLE_SHEET_MIME)

    class NewProvider:
        async def sheet_tabs(self, file_id: str) -> list[SheetTab]:
            assert file_id == "file-1"
            return [SheetTab("West'-26 Rooms", 0)]

    class LegacyProvider:
        async def sheet_tab_ids(self, file_id: str) -> dict[str, int]:
            return {"Roster": 7}

    assert await sheet_tabs(NewProvider(), file_info) == [SheetTab("West'-26 Rooms", 0)]
    assert await sheet_tabs(LegacyProvider(), file_info) == [SheetTab("Roster", 7)]


def test_sheets_addresser_uses_recorded_real_tab_title_and_gid_zero() -> None:
    table = SimpleNamespace(
        id=uuid.uuid4(),
        connector_config_id=uuid.uuid4(),
        display_name="SITE WORK LOG - West-26 Rooms",
        source_path="1FakeSheetForTests_00000000000000000000000A#sheet=West-26 Rooms",
        source_filename="SITE WORK LOG.xlsx#West-26 Rooms",
    )
    row = {
        INTERNAL_ROW_ID_COLUMN: "r43",
        INTERNAL_SHEET_POSITION_COLUMN: json.dumps(
            {"row": 43, "col": 1, "gid": 0, "tab": "West'-26 Rooms"}
        ),
        "site_name": "Nole Vanson",
        "date_last_inspected": "2024-02-14 00:00:00",
    }
    cell = SourceCell(
        table=table,  # type: ignore[arg-type]
        transaction_id=None,
        row=row,
        column="date_last_inspected",
        columns=(
            INTERNAL_ROW_ID_COLUMN,
            INTERNAL_SHEET_POSITION_COLUMN,
            "site_name",
            "date_last_inspected",
        ),
    )

    call = SheetsAddresser().address(None, [CellWrite(cell=cell, value="2026-04-01", check=True)])

    assert call.record["sheet"] == "West'-26 Rooms"
    assert call.record["sheet_id"] == 0
    assert call.locations["date_last_inspected"] == ("SITE WORK LOG / West'-26 Rooms, cell B43")
    assert call.location_urls["date_last_inspected"].endswith("?gid=0#gid=0&range=B43")


def test_row_origin_sheet_location_surfaces_real_tab_title_and_gid_zero(
    db_session: Any, project: Any
) -> None:
    connector = ConnectorConfig(
        tenant_id=project.tenant_id,
        project_id=project.id,
        connector_type="google_drive",
        display_name="Roster drive",
        credentials_encrypted="",
    )
    db_session.add(connector)
    db_session.flush()
    table = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="SITE WORK LOG - West-26 Rooms",
        pg_table_name=f"test_origin_{uuid.uuid4().hex[:10]}",
        source_path="1FakeSheetForTests_00000000000000000000000A#sheet=West-26 Rooms",
        source_filename="SITE WORK LOG.xlsx#West-26 Rooms",
        connector_config_id=connector.id,
        columns=[{"name": "site_name", "type": "TEXT"}],
        row_count=1,
    )
    db_session.add(table)
    db_session.commit()

    loc = sheet_location(
        db_session,
        table,
        {
            INTERNAL_SHEET_POSITION_COLUMN: json.dumps(
                {"row": 43, "col": 1, "gid": 0, "tab": "West'-26 Rooms"}
            )
        },
        reader_sees_connector=lambda _connector: True,
    )

    assert loc is not None
    assert loc["tab"] == "West'-26 Rooms"
    assert loc["tab_id"] == 0
    assert loc["tab_url"].endswith("#gid=0")


def _row_payload(values: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "sheets": [
            {
                "properties": {"title": "Acme Choir Members", "sheetId": 123456789},
                "data": [{"rowData": [{"values": values}]}],
            }
        ]
    }


def test_positional_write_refuses_spilled_array_formula_cell_and_direct_formula() -> None:
    spilled_date = {
        "effectiveValue": {"numberValue": 45336},
        "formattedValue": "February 14, 2024",
        "effectiveFormat": DATE_FORMAT,
    }
    direct_formula = {
        "userEnteredValue": {"formulaValue": "=A3"},
        "effectiveValue": {"stringValue": "Nole Vanson"},
        "formattedValue": "Nole Vanson",
    }

    with pytest.raises(ConnectorWriteError, match="filled by a formula") as spilled:
        write_positional(
            {
                "spreadsheet_id": "1abc",
                "sheet": "Acme Choir Members",
                "row": 3,
                "cells": {"B": "2026-04-01"},
                "expected": {"A": "Nole Vanson", "B": "2024-02-14 00:00:00"},
            },
            read_row=lambda _s, _r: _row_payload([{"formattedValue": "Nole Vanson"}, spilled_date]),
            batch=lambda _req: pytest.fail("must not overwrite spilled formula"),
            entered=_entered,
        )
    assert spilled.value.status_code == 409

    with pytest.raises(ConnectorWriteError, match="contains a formula") as direct:
        write_positional(
            {
                "spreadsheet_id": "1abc",
                "sheet": "Acme Choir Members",
                "row": 3,
                "cells": {"A": "Other"},
                "expected": {"A": "Nole Vanson"},
            },
            read_row=lambda _s, _r: _row_payload([direct_formula]),
            batch=lambda _req: pytest.fail("must not overwrite direct formula"),
            entered=_entered,
        )
    assert direct.value.status_code == 409


def test_positional_write_still_matches_formula_date_guard_when_editing_non_formula_cell() -> None:
    sent: list[list[dict[str, Any]]] = []
    spilled_date = {
        "effectiveValue": {"numberValue": 45336},
        "formattedValue": "February 14, 2024",
        "effectiveFormat": DATE_FORMAT,
    }
    editable_status = {
        "userEnteredValue": {"stringValue": "Active"},
        "effectiveValue": {"stringValue": "Active"},
        "formattedValue": "Active",
    }

    write_positional(
        {
            "spreadsheet_id": "1abc",
            "sheet": "Acme Choir Members",
            "row": 3,
            "cells": {"B": "Inactive"},
            "expected": {"A": "2024-02-14", "B": "Active"},
        },
        read_row=lambda _s, _r: _row_payload([spilled_date, editable_status]),
        batch=sent.append,
        entered=_entered,
    )
    assert sent[0][0]["updateCells"]["rows"] == [
        {"values": [{"userEnteredValue": {"stringValue": "Inactive"}}]}
    ]


def test_keyed_sheets_update_refuses_spilled_formula_cell(
    monkeypatch: Any, writer_api: Any, write_context: Any
) -> None:
    stub_connection(monkeypatch, MODULE, {"refresh_token": "r", "granted_scopes": [SHEETS_SCOPE]})
    monkeypatch.setattr(f"{MODULE}.access_token_from_credentials", lambda spec, secrets: "ya29")
    tab_payload = {
        "properties": {"sheetId": 123456789, "title": "Acme Choir Members"},
        "data": [
            {
                "rowData": [
                    {
                        "values": [
                            {"formattedValue": "Site"},
                            {"formattedValue": "Inspected Date"},
                        ]
                    },
                    {
                        "values": [
                            {
                                "formattedValue": "Nole Vanson",
                                "userEnteredValue": {"stringValue": "Nole Vanson"},
                            },
                            {
                                "effectiveValue": {"numberValue": 45336},
                                "formattedValue": "February 14, 2024",
                                "effectiveFormat": DATE_FORMAT,
                            },
                        ]
                    },
                ]
            }
        ],
    }
    writer_api.on("GET", SHEET, Reply(body={"sheets": [tab_payload]}))

    with pytest.raises(ConnectorWriteError, match="filled by a formula") as caught:
        GoogleSheetsWriter().write(
            write_context,
            record_type="Row",
            operation="update",
            record={
                "spreadsheet_id": "roster-1",
                "sheet": "Acme Choir Members",
                "key_column": "Site",
                "key_value": "Nole Vanson",
                "values": {"Inspected Date": "2026-04-01"},
                "expected": {"Site": "Nole Vanson", "Inspected Date": "2024-02-14"},
            },
            request_id="r1",
        )
    assert caught.value.status_code == 409
    assert writer_api.calls("POST", BATCH) == []
