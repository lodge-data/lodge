"""Range, cell, and sheet helpers for spreadsheet workbook actions."""

from __future__ import annotations

import math
import re
from typing import Any

from backend.core.spreadsheets.workbook import (
    DEFAULT_WORKSHEET_COLUMN_COUNT,
    DEFAULT_WORKSHEET_ROW_COUNT,
)
from backend.core.spreadsheets.workbook_action_types import (
    _CELL_SCALAR_TYPES,
    _MAX_ACTION_CELLS,
    _MAX_ACTION_ROWS,
    SpreadsheetActionError,
    WorkbookRange,
)

_CELL_REF_RE = re.compile(r"^([A-Za-z]+)([1-9][0-9]*)$")


def _action_payload(action_input: dict[str, Any]) -> dict[str, Any]:
    nested = action_input.get("input")
    payload = dict(nested) if isinstance(nested, dict) else dict(action_input)
    payload.pop("action", None)
    payload.pop("workspace_id", None)
    return payload


def _sheets(state: dict[str, Any]) -> dict[str, dict[str, Any]]:
    sheets = state.get("sheets")
    if not isinstance(sheets, dict):
        raise SpreadsheetActionError("workbook has no sheets")
    return sheets  # type: ignore[return-value]


def _sheet_order(state: dict[str, Any]) -> list[str]:
    order = state.get("sheetOrder")
    sheets = _sheets(state)
    ids = (
        list(dict.fromkeys(str(sheet_id) for sheet_id in order)) if isinstance(order, list) else []
    )
    ids.extend(sheet_id for sheet_id in sheets if sheet_id not in ids)
    return [sheet_id for sheet_id in ids if sheet_id in sheets]


def _sheet(state: dict[str, Any], sheet_id: str) -> dict[str, Any]:
    sheet = _sheets(state).get(sheet_id)
    if not isinstance(sheet, dict):
        raise SpreadsheetActionError(f"sheet {sheet_id!r} not found")
    return sheet


def _sheet_id(state: dict[str, Any], payload: dict[str, Any], *, key: str = "sheet_id") -> str:
    value = payload.get(key) or payload.get("sheetId")
    if value:
        return str(value)
    order = _sheet_order(state)
    if not order:
        raise SpreadsheetActionError("workbook has no sheets")
    return order[0]


def _optional_sheet_id(state: dict[str, Any], payload: dict[str, Any]) -> str | None:
    value = payload.get("sheet_id") or payload.get("sheetId")
    if value is None:
        return None
    return _sheet_id(state, payload)


def _cell_data(sheet: dict[str, Any]) -> dict[str, Any]:
    cell_data = sheet.get("cellData")
    return dict(cell_data) if isinstance(cell_data, dict) else {}


def _row(cell_data: dict[str, Any], row_idx: int) -> dict[str, Any]:
    row = cell_data.get(str(row_idx))
    return dict(row) if isinstance(row, dict) else {}


def _normalize_cell(value: Any) -> dict[str, Any]:
    if isinstance(value, _CELL_SCALAR_TYPES):
        return {"v": value}
    if not isinstance(value, dict):
        raise SpreadsheetActionError("cell value must be a scalar or cell object")
    cell = dict(value)
    formula = cell.get("f")
    if formula is not None:
        if not isinstance(formula, str) or not formula.startswith("="):
            raise SpreadsheetActionError("formula cells must use an '=' formula string")
        if "v" not in cell:
            raise SpreadsheetActionError("formula cells require cached value v")
    if "v" in cell and not isinstance(cell["v"], _CELL_SCALAR_TYPES):
        raise SpreadsheetActionError("cell v must be a scalar")
    for key in ("s", "t", "ref", "si", "xf"):
        if (
            key in cell
            and cell[key] is not None
            and not isinstance(cell[key], (str, int, float, bool))
        ):
            raise SpreadsheetActionError(f"cell {key} must be scalar")
    allowed = {"v", "f", "s", "t", "p", "ref", "si", "xf", "custom"}
    return {key: value for key, value in cell.items() if key in allowed}


def _index(value: Any, label: str) -> int:
    try:
        parsed = int(str(value))
    except (TypeError, ValueError):
        raise SpreadsheetActionError(f"{label} must be a nonnegative integer") from None
    if parsed < 0:
        raise SpreadsheetActionError(f"{label} must be a nonnegative integer")
    return parsed


def _optional_index(value: Any) -> int | None:
    if value is None:
        return None
    return _index(value, "index")


def _positive_int(value: Any, label: str) -> int:
    parsed = _index(value, label)
    if parsed <= 0:
        raise SpreadsheetActionError(f"{label} must be positive")
    return parsed


def _positive_number(value: Any, label: str) -> float:
    if not isinstance(value, (int, float)) or not math.isfinite(float(value)) or float(value) <= 0:
        raise SpreadsheetActionError(f"{label} must be a positive number")
    return float(value)


def _nonempty_string(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise SpreadsheetActionError(f"{label} is required")
    return value.strip()[:512]


def _assert_bounds(row: int, col: int) -> None:
    if row >= DEFAULT_WORKSHEET_ROW_COUNT:
        raise SpreadsheetActionError("row index exceeds Excel-compatible limit")
    if col >= DEFAULT_WORKSHEET_COLUMN_COUNT:
        raise SpreadsheetActionError("column index exceeds Excel-compatible limit")


def _range_from_payload(
    payload: dict[str, Any],
    *,
    default_sheet_id: str,
    require_end: bool = True,
) -> WorkbookRange:
    raw = payload.get("range")
    if isinstance(raw, str):
        merged = _a1_range(raw)
    elif isinstance(raw, dict):
        merged = {**raw}
    else:
        merged = payload
    start_row = _index(merged.get("startRow", merged.get("start_row", 0)), "start_row")
    start_col = _index(merged.get("startColumn", merged.get("start_column", 0)), "start_column")
    if require_end:
        end_row = _index(merged.get("endRow", merged.get("end_row", start_row)), "end_row")
        end_col = _index(merged.get("endColumn", merged.get("end_column", start_col)), "end_column")
    else:
        end_row = _index(merged.get("endRow", merged.get("end_row", start_row)), "end_row")
        end_col = _index(merged.get("endColumn", merged.get("end_column", start_col)), "end_column")
    start_row, end_row = sorted((start_row, end_row))
    start_col, end_col = sorted((start_col, end_col))
    _assert_bounds(end_row, end_col)
    cell_count = (end_row - start_row + 1) * (end_col - start_col + 1)
    if cell_count > _MAX_ACTION_CELLS:
        raise SpreadsheetActionError(f"range exceeds cell cap {_MAX_ACTION_CELLS}")
    return {
        "sheetId": default_sheet_id,
        "startRow": start_row,
        "startColumn": start_col,
        "endRow": end_row,
        "endColumn": end_col,
    }


def _a1_range(value: str) -> dict[str, int]:
    token = value.split("!", 1)[-1].replace("$", "")
    parts = token.split(":")
    if len(parts) == 1:
        parts.append(parts[0])
    if len(parts) != 2:
        raise SpreadsheetActionError(f"invalid A1 range {value!r}")
    start = _cell_ref(parts[0])
    end = _cell_ref(parts[1])
    return {
        "startRow": min(start[0], end[0]),
        "startColumn": min(start[1], end[1]),
        "endRow": max(start[0], end[0]),
        "endColumn": max(start[1], end[1]),
    }


def _cell_ref(value: str) -> tuple[int, int]:
    match = _CELL_REF_RE.match(value.strip())
    if not match:
        raise SpreadsheetActionError(f"invalid cell reference {value!r}")
    if len(match.group(1)) > 3:
        raise SpreadsheetActionError("column index exceeds Excel-compatible limit")
    if len(match.group(2)) > 7:
        raise SpreadsheetActionError("row index exceeds Excel-compatible limit")
    column = 0
    for char in match.group(1).upper():
        column = column * 26 + (ord(char) - 64)
    return int(match.group(2)) - 1, column - 1


def _iter_range(range_spec: WorkbookRange):
    for row_idx in range(range_spec["startRow"], range_spec["endRow"] + 1):
        for col_idx in range(range_spec["startColumn"], range_spec["endColumn"] + 1):
            yield row_idx, col_idx


def _matrix_budget(value: Any, *, start_row: int = 0, start_column: int = 0) -> None:
    if value is None:
        return
    if not isinstance(value, list):
        raise SpreadsheetActionError("values must be a two-dimensional array")
    if len(value) > _MAX_ACTION_ROWS:
        raise SpreadsheetActionError(f"row write cap is {_MAX_ACTION_ROWS}")
    if any(not isinstance(row, list) for row in value):
        raise SpreadsheetActionError("values must be a two-dimensional array")
    if sum(len(row) for row in value) > _MAX_ACTION_CELLS:
        raise SpreadsheetActionError(f"cell write cap is {_MAX_ACTION_CELLS}")
    if value:
        end_row = start_row + len(value) - 1
        end_column = start_column + max(map(len, value), default=0) - 1
        _assert_bounds(end_row, end_column)


def _cell_matrix_from_values(values: Any) -> dict[str, Any]:
    _matrix_budget(values)
    if values in (None, []):
        return {}
    if not isinstance(values, list):
        raise SpreadsheetActionError("values must be a two-dimensional array")
    cell_data: dict[str, Any] = {}
    for row_idx, row_values in enumerate(values):
        if not isinstance(row_values, list):
            raise SpreadsheetActionError("values must be a two-dimensional array")
        row: dict[str, Any] = {}
        for col_idx, value in enumerate(row_values):
            row[str(col_idx)] = _normalize_cell(value)
        if row:
            cell_data[str(row_idx)] = row
    return cell_data
