"""Reject oversized workbook action shapes before loading workbook state."""

from __future__ import annotations

import sys
from typing import Any

from backend.core.spreadsheets.workbook_action_range_helpers import (
    _action_payload,
    _assert_bounds,
    _index,
    _matrix_budget,
    _range_from_payload,
)
from backend.core.spreadsheets.workbook_action_types import (
    _MAX_ACTION_CELLS,
    _MAX_ACTION_ROWS,
    _MAX_ACTION_SHEETS,
    SpreadsheetActionError,
)

_RANGE_ACTIONS = frozenset(
    {
        "read_range",
        "write_range",
        "clear_range",
        "format_range",
        "merge_cells",
        "set_formulas",
        "sort_range",
        "set_filter",
        "set_conditional_formatting",
        "set_data_validation",
    }
)


def validate_workbook_action_shape(action_input: dict[str, Any]) -> None:
    """Check all dimensions derived from an action, independent of saved state."""
    action = str(action_input.get("action") or "").strip()
    payload = _action_payload(action_input)
    if action in _RANGE_ACTIONS:
        spec = _range_from_payload(payload, default_sheet_id="")
        if action == "write_range":
            matrix = (
                payload.get("cells") if payload.get("cells") is not None else payload.get("values")
            )
            _matrix_budget(matrix, start_row=spec["startRow"], start_column=spec["startColumn"])
        elif action == "set_formulas":
            for matrix in (
                payload.get("formulas"),
                payload.get("cached_values", payload.get("values")),
            ):
                _matrix_budget(matrix, start_row=spec["startRow"], start_column=spec["startColumn"])
    elif action == "create_sheet":
        _matrix_budget(payload.get("values"))
    elif action == "write_cells":
        patch = payload.get("patch")
        if not isinstance(patch, dict) or len(patch) > _MAX_ACTION_SHEETS:
            raise SpreadsheetActionError("invalid patch or too many sheets")
        count = 0
        for sheet in patch.values():
            if not isinstance(sheet, dict) or len(sheet) > _MAX_ACTION_ROWS:
                raise SpreadsheetActionError("invalid patch or too many rows")
            for row_key, row in sheet.items():
                if not isinstance(row, dict):
                    raise SpreadsheetActionError("patch row must be an object")
                count += len(row)
                if count > _MAX_ACTION_CELLS:
                    raise SpreadsheetActionError(f"cell write cap is {_MAX_ACTION_CELLS}")
                row_index = _index(row_key, "row")
                for col_key in row:
                    _assert_bounds(row_index, _index(col_key, "column"))
    elif action in {"create_pivot_sheet", "add_technical_indicators"}:
        if payload.get("source_range") is not None:
            _range_from_payload({"range": payload["source_range"]}, default_sheet_id="")
    elif action == "create_chart":
        for key in ("data_range", "anchor_range", "range"):
            if payload.get(key) is not None:
                _range_from_payload({"range": payload[key]}, default_sheet_id="")
    elif action in {"read_formulas", "read_styles"}:
        _, offset, _ = _inspection_page(payload)
        if offset and not isinstance(action_input.get("expected_revision"), str):
            raise SpreadsheetActionError("expected_revision is required when continuing a page")


def _inspection_page(payload: dict[str, Any]) -> tuple[int, int, bool]:
    """Validate inspection paging before retrieving the workbook."""
    maximum = 10_000
    explicit = "page_size" in payload or "offset" in payload
    size = payload.get("page_size", maximum)
    offset = payload.get("offset", 0)
    if isinstance(size, bool) or not isinstance(size, int) or not 1 <= size <= maximum:
        raise SpreadsheetActionError(f"page_size must be between 1 and {maximum}")
    if (
        isinstance(offset, bool)
        or not isinstance(offset, int)
        or not 0 <= offset <= sys.maxsize // 2
    ):
        raise SpreadsheetActionError("offset must be a nonnegative supported integer")
    return size, offset, explicit
