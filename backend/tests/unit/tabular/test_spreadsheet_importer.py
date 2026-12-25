"""Tests for importing original workbook blobs into Univer state."""

from __future__ import annotations

import io

import pytest
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

import backend.core.spreadsheets.importer as importer_mod
import backend.core.spreadsheets.workbook as workbook_bounds_mod
from backend.core.spreadsheets.importer import import_source_workbook

pytestmark = pytest.mark.unit


def _styled_workbook_bytes() -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "Summary"
    ws.sheet_properties.tabColor = "1072BA"
    ws.freeze_panes = "B2"
    ws.merge_cells("C1:D1")
    ws.row_dimensions[1].height = 24
    ws.column_dimensions["A"].width = 18
    ws["A1"] = "Revenue"
    ws["A1"].font = Font(name="Aptos", bold=True, color="FFFFFFFF")
    ws["A1"].fill = PatternFill("solid", fgColor="FF1F4E79")
    ws["A1"].border = Border(bottom=Side(style="thin", color="FF000000"))
    ws["A1"].alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    ws["A2"] = 10
    ws["A3"] = 20
    ws["B2"] = "=SUM(A2:A3)"
    ws["B2"].number_format = "$#,##0"

    hidden = wb.create_sheet("Hidden Inputs")
    hidden.sheet_state = "hidden"
    hidden["A1"] = "secret"

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_import_source_workbook_preserves_workbook_structure_and_styles() -> None:
    result = import_source_workbook(
        data=_styled_workbook_bytes(),
        filename="budget.xlsx",
        mime_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        workbook_name="Budget",
    )

    state = result.state_json
    assert result.normalized_mime_type == (
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    assert state["sheetOrder"] == ["sheet1", "sheet2"]
    assert state["name"] == "Budget"
    assert state["custom"]["lodge"]["source_import"] == "document_blob"

    summary = state["sheets"]["sheet1"]
    assert summary["name"] == "Summary"
    assert summary["tabColor"] == "#1072BA"
    assert summary["freeze"] == {
        "xSplit": 1,
        "ySplit": 1,
        "startRow": 1,
        "startColumn": 1,
    }
    assert summary["mergeData"] == [{"startRow": 0, "startColumn": 2, "endRow": 0, "endColumn": 3}]
    assert summary["rowData"]["0"]["h"] == 24.0
    assert summary["columnData"]["0"]["w"] == 126.0
    assert summary["cellData"]["0"]["0"]["v"] == "Revenue"
    assert summary["cellData"]["1"]["1"]["f"] == "=SUM(A2:A3)"

    style_id = summary["cellData"]["0"]["0"]["s"]
    style = state["styles"][style_id]
    assert style["bl"] == 1
    assert style["bg"]["rgb"] == "#1F4E79"
    assert style["bd"]["b"]["s"] == 1
    assert style["ht"] == 2
    assert style["vt"] == 2
    assert style["tb"] == 3

    hidden = state["sheets"]["sheet2"]
    assert hidden["name"] == "Hidden Inputs"
    assert hidden["hidden"] == 1


def test_import_source_workbook_respects_workbook_size_limits(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(importer_mod, "DEFAULT_WORKSHEET_ROW_COUNT", 2)
    monkeypatch.setattr(importer_mod, "DEFAULT_WORKSHEET_COLUMN_COUNT", 1)
    monkeypatch.setattr(workbook_bounds_mod, "DEFAULT_WORKSHEET_ROW_COUNT", 2)
    monkeypatch.setattr(workbook_bounds_mod, "DEFAULT_WORKSHEET_COLUMN_COUNT", 1)

    wb = Workbook()
    ws = wb.active
    ws["A1"] = "kept"
    ws["B1"] = "trimmed-column"
    ws["A2"] = "kept-row"
    ws["A3"] = "trimmed-row"
    buf = io.BytesIO()
    wb.save(buf)

    result = import_source_workbook(
        data=buf.getvalue(),
        filename="small-limit.xlsx",
        mime_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        workbook_name="Small Limit",
    )

    sheet = result.state_json["sheets"]["sheet1"]
    assert sheet["rowCount"] == 2
    assert sheet["columnCount"] == 1
    assert sheet["cellData"]["0"]["0"]["v"] == "kept"
    assert "1" not in sheet["cellData"]["0"]
    assert "2" not in sheet["cellData"]
