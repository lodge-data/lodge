"""Locator helpers for spreadsheet agent tool provenance."""

from __future__ import annotations

from typing import Any

from backend.models.tables.spreadsheets import SpreadsheetWorkspace


def locator_for_workbook_action(
    ws: SpreadsheetWorkspace,
    tool_input: dict[str, Any],
    result: dict[str, Any],
) -> dict[str, Any] | None:
    raw_input = tool_input.get("input")
    payload: dict[str, Any] = raw_input if isinstance(raw_input, dict) else tool_input
    state_json = ws.state_json if isinstance(ws.state_json, dict) else {}
    action = str(tool_input.get("action") or "")
    sheet = sheet_name(state_json, payload, result)
    if action == "write_cells":
        patch = tool_input.get("patch")
        if isinstance(patch, dict) and len(patch) == 1:
            sheet_id, rows = next(iter(patch.items()))
            sheet = sheet_name(state_json, {"sheet_id": sheet_id}, result)
            cells = cells_from_patch(rows)
            if len(cells) == 1:
                return {"sheet": sheet, "cell_addresses": cells}
            if cells:
                return {"sheet": sheet, "range": bounding_range(cells)}
        return {"sheet": sheet} if sheet else None
    if action in {
        "write_range",
        "clear_range",
        "format_range",
        "set_formulas",
        "sort_range",
        "set_filter",
        "set_conditional_formatting",
        "set_data_validation",
        "merge_cells",
    }:
        range_label = payload.get("range")
        if isinstance(range_label, str) and range_label:
            return {"sheet": sheet, "range": range_label} if sheet else {"range": range_label}
        return {"sheet": sheet, "range": range_from_payload(payload)} if sheet else None
    if action == "create_pivot_sheet":
        pivot_sheet = result.get("pivot_sheet_id")
        if isinstance(pivot_sheet, str):
            sheet = sheet_name(state_json, {"sheet_id": pivot_sheet}, result)
        return {"sheet": sheet} if sheet else None
    return {"sheet": sheet} if sheet else None


def sheet_name(
    state_json: dict[str, Any],
    payload: dict[str, Any],
    result: dict[str, Any],
) -> str | None:
    sheet_id = (
        payload.get("sheet_id")
        or payload.get("source_sheet_id")
        or result.get("sheet_id")
        or result.get("pivot_sheet_id")
    )
    if not isinstance(sheet_id, str) or not sheet_id:
        sheets = state_json.get("sheets")
        if isinstance(sheets, dict):
            first = next(iter(sheets), None)
            sheet_id = first if isinstance(first, str) else None
    sheets = state_json.get("sheets")
    if isinstance(sheets, dict) and isinstance(sheet_id, str):
        sheet = sheets.get(sheet_id)
        if isinstance(sheet, dict) and isinstance(sheet.get("name"), str):
            return str(sheet["name"])
    return sheet_id if isinstance(sheet_id, str) else None


def range_from_payload(payload: dict[str, Any]) -> str:
    start_row = int(payload.get("start_row", payload.get("row", 0)) or 0)
    start_col = int(payload.get("start_column", payload.get("column", 0)) or 0)
    end_row = int(payload.get("end_row", start_row) or start_row)
    end_col = int(payload.get("end_column", start_col) or start_col)
    start = cell_ref(start_row, start_col)
    end = cell_ref(end_row, end_col)
    return start if start == end else f"{start}:{end}"


def cells_from_patch(rows: Any) -> list[str]:
    if not isinstance(rows, dict):
        return []
    cells: list[str] = []
    for row_key, cols in rows.items():
        if not isinstance(cols, dict):
            continue
        try:
            row = int(str(row_key))
        except ValueError:
            continue
        for col_key in cols:
            try:
                col = int(str(col_key))
            except ValueError:
                continue
            cells.append(cell_ref(row, col))
    return cells[:100]


def bounding_range(cells: list[str]) -> str:
    parsed: list[tuple[int, int]] = [
        parsed_cell for cell in cells if (parsed_cell := parse_cell_ref(cell)) is not None
    ]
    if not parsed:
        return cells[0]
    rows = [row for row, _col in parsed]
    cols = [col for _row, col in parsed]
    return f"{cell_ref(min(rows), min(cols))}:{cell_ref(max(rows), max(cols))}"


def parse_cell_ref(cell: str) -> tuple[int, int] | None:
    letters = ""
    digits = ""
    for ch in cell:
        if ch.isalpha():
            letters += ch.upper()
        elif ch.isdigit():
            digits += ch
    if not letters or not digits:
        return None
    col = 0
    for ch in letters:
        col = col * 26 + (ord(ch) - 64)
    return int(digits) - 1, col - 1


def cell_ref(row: int, col: int) -> str:
    col += 1
    letters = ""
    while col:
        col, rem = divmod(col - 1, 26)
        letters = chr(65 + rem) + letters
    return f"{letters}{row + 1}"
