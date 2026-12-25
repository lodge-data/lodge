"""Shared helpers for persisted Univer spreadsheet workbook state."""

from __future__ import annotations

from typing import Any

# Match Excel's worksheet grid: Excel is finite, not actually
# infinite, but 1,048,576 rows by 16,384 columns (A:XFD) feels
# effectively unbounded in normal editing. Univer sheets are also
# finite per sheet via rowCount / columnCount, so seed a large canvas
# instead of coupling the visible grid to the source DataTable shape.
DEFAULT_WORKSHEET_ROW_COUNT = 1_048_576
DEFAULT_WORKSHEET_COLUMN_COUNT = 16_384
DEFAULT_SHEET_ID = "sheet1"


class SpreadsheetWorkbookBoundsError(ValueError):
    """Raised when inbound workbook state exceeds Excel-compatible bounds."""


def nonnegative_int(value: object) -> int | None:
    try:
        parsed = int(str(value))
    except (TypeError, ValueError):
        return None
    return parsed if parsed >= 0 else None


def positive_count(value: object) -> int:
    parsed = nonnegative_int(value)
    return parsed if parsed is not None and parsed > 0 else 0


def cell_data_bounds(cell_data: Any) -> tuple[int, int]:
    """Return minimum row/column counts needed to display cellData."""
    if not isinstance(cell_data, dict):
        return (0, 0)
    max_row = -1
    max_col = -1
    for row_key, row_value in cell_data.items():
        row_idx = nonnegative_int(row_key)
        if row_idx is None or not isinstance(row_value, dict):
            continue
        max_row = max(max_row, row_idx)
        for col_key in row_value.keys():
            col_idx = nonnegative_int(col_key)
            if col_idx is not None:
                max_col = max(max_col, col_idx)
    return (
        max_row + 1 if max_row >= 0 else 0,
        max_col + 1 if max_col >= 0 else 0,
    )


def _trim_cell_data_to_bounds(cell_data: Any) -> dict[str, Any]:
    if not isinstance(cell_data, dict):
        return {}

    trimmed: dict[str, Any] = {}
    for row_key, row_value in cell_data.items():
        row_idx = nonnegative_int(row_key)
        if (
            row_idx is None
            or row_idx >= DEFAULT_WORKSHEET_ROW_COUNT
            or not isinstance(row_value, dict)
        ):
            continue
        row: dict[str, Any] = {}
        for col_key, cell in row_value.items():
            col_idx = nonnegative_int(col_key)
            if col_idx is None or col_idx >= DEFAULT_WORKSHEET_COLUMN_COUNT:
                continue
            row[str(col_key)] = cell
        if row:
            trimmed[str(row_key)] = row
    return trimmed


def _raise_if_sheet_exceeds_limits(
    sheet_id: str,
    sheet: dict[str, Any],
    min_rows: int,
    min_cols: int,
) -> None:
    row_count = positive_count(sheet.get("rowCount"))
    if row_count > DEFAULT_WORKSHEET_ROW_COUNT:
        raise SpreadsheetWorkbookBoundsError(
            f"Sheet {sheet_id!r} rowCount exceeds Excel-compatible limit "
            f"{DEFAULT_WORKSHEET_ROW_COUNT}"
        )
    column_count = positive_count(sheet.get("columnCount"))
    if column_count > DEFAULT_WORKSHEET_COLUMN_COUNT:
        raise SpreadsheetWorkbookBoundsError(
            f"Sheet {sheet_id!r} columnCount exceeds Excel-compatible limit "
            f"{DEFAULT_WORKSHEET_COLUMN_COUNT}"
        )
    if min_rows > DEFAULT_WORKSHEET_ROW_COUNT:
        raise SpreadsheetWorkbookBoundsError(
            f"Sheet {sheet_id!r} cellData row index exceeds Excel-compatible "
            f"limit {DEFAULT_WORKSHEET_ROW_COUNT - 1}"
        )
    if min_cols > DEFAULT_WORKSHEET_COLUMN_COUNT:
        raise SpreadsheetWorkbookBoundsError(
            f"Sheet {sheet_id!r} cellData column index exceeds Excel-compatible "
            f"limit {DEFAULT_WORKSHEET_COLUMN_COUNT - 1}"
        )


def blank_workbook_state(name: str | None = None) -> dict[str, Any]:
    return {
        "id": "workbook-1",
        "name": name or "Spreadsheet",
        "sheetOrder": [DEFAULT_SHEET_ID],
        "sheets": {
            DEFAULT_SHEET_ID: {
                "id": DEFAULT_SHEET_ID,
                "name": "Sheet1",
                "rowCount": DEFAULT_WORKSHEET_ROW_COUNT,
                "columnCount": DEFAULT_WORKSHEET_COLUMN_COUNT,
                "cellData": {},
            }
        },
    }


def normalize_workbook_bounds(
    state_json: dict[str, Any] | None,
    *,
    enforce_excel_limits: bool = False,
    workbook_name: str | None = None,
) -> dict[str, Any]:
    """Ensure a Univer workbook has an Excel-sized editable canvas.

    This preserves existing cells and metadata while lifting undersized
    rowCount / columnCount values. It also gives blank workspaces an
    explicit workbook instead of relying on Univer's small default.
    """
    state = dict(state_json or {})
    sheets_raw = state.get("sheets")
    if not isinstance(sheets_raw, dict) or not sheets_raw:
        blank = blank_workbook_state(workbook_name)
        if isinstance(state.get("id"), str):
            blank["id"] = state["id"]
        if isinstance(state.get("name"), str):
            blank["name"] = state["name"]
        return blank

    sheets: dict[str, dict[str, Any]] = {}
    for raw_sheet_id, raw_sheet in sheets_raw.items():
        if not isinstance(raw_sheet, dict):
            continue
        sheet_id = str(raw_sheet_id)
        sheet = dict(raw_sheet)
        raw_cell_data = sheet.get("cellData")
        min_rows, min_cols = cell_data_bounds(raw_cell_data)
        if enforce_excel_limits:
            _raise_if_sheet_exceeds_limits(sheet_id, sheet, min_rows, min_cols)
        sheet["id"] = str(sheet.get("id") or sheet_id)
        sheet["rowCount"] = DEFAULT_WORKSHEET_ROW_COUNT
        sheet["columnCount"] = DEFAULT_WORKSHEET_COLUMN_COUNT
        sheet["cellData"] = _trim_cell_data_to_bounds(raw_cell_data)
        sheets[sheet_id] = sheet

    if not sheets:
        return blank_workbook_state(workbook_name)

    order: list[str] = []
    raw_order = state.get("sheetOrder")
    if isinstance(raw_order, list):
        order = [str(sheet_id) for sheet_id in raw_order if str(sheet_id) in sheets]
    order.extend(sheet_id for sheet_id in sheets if sheet_id not in order)

    state["id"] = str(state.get("id") or "workbook-1")
    if workbook_name and not isinstance(state.get("name"), str):
        state["name"] = workbook_name
    state["sheetOrder"] = order
    state["sheets"] = sheets
    return state
