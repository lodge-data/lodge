"""Validated actions for Univer spreadsheet workbook JSON.

The service in this module is deliberately storage-agnostic: callers
hand it workbook state plus an action payload, and it returns the next
workbook state plus a small result dict. Both the agent tool and HTTP
endpoint use this path so spreadsheet mutations have one validation
contract.
"""

from __future__ import annotations

from typing import Any

from backend.core.spreadsheets.workbook import normalize_workbook_bounds
from backend.core.spreadsheets.workbook_action_analysis import (
    SpreadsheetWorkbookAnalysisActionsMixin,
)
from backend.core.spreadsheets.workbook_action_budget import validate_workbook_action_shape
from backend.core.spreadsheets.workbook_action_grid import SpreadsheetWorkbookGridActionsMixin
from backend.core.spreadsheets.workbook_action_meta_helpers import _bump_state_version, _lodge_meta
from backend.core.spreadsheets.workbook_action_queries import (
    SpreadsheetWorkbookQueryActionsMixin,
)
from backend.core.spreadsheets.workbook_action_range_helpers import _action_payload
from backend.core.spreadsheets.workbook_action_types import (
    SpreadsheetActionError,
    SpreadsheetActionResult,
    SpreadsheetReadLimitError,
)


class SpreadsheetWorkbookActionService(
    SpreadsheetWorkbookGridActionsMixin,
    SpreadsheetWorkbookAnalysisActionsMixin,
    SpreadsheetWorkbookQueryActionsMixin,
):
    """Apply and query spreadsheet workbook actions."""

    def __init__(self, *, workspace_id: str, workbook_name: str | None = None) -> None:
        self._workspace_id = workspace_id
        self._workbook_name = workbook_name

    def apply(
        self,
        state_json: dict[str, Any] | None,
        action_input: dict[str, Any],
    ) -> SpreadsheetActionResult:
        if not isinstance(action_input, dict):
            raise SpreadsheetActionError("action payload must be an object")
        action = str(action_input.get("action") or "").strip()
        if not action:
            raise SpreadsheetActionError("action is required")
        validate_workbook_action_shape(action_input)
        state = normalize_workbook_bounds(state_json or {}, workbook_name=self._workbook_name)
        payload = _action_payload(action_input)
        handlers = {
            "write_cells": self._write_cells,
            "create_sheet": self._create_sheet,
            "rename_sheet": self._rename_sheet,
            "delete_sheet": self._delete_sheet,
            "write_range": self._write_range,
            "clear_range": self._clear_range,
            "insert_rows": self._insert_rows,
            "delete_rows": self._delete_rows,
            "insert_columns": self._insert_columns,
            "delete_columns": self._delete_columns,
            "format_range": self._format_range,
            "set_column_widths": self._set_column_widths,
            "freeze_panes": self._freeze_panes,
            "merge_cells": self._merge_cells,
            "set_formulas": self._set_formulas,
            "sort_range": self._sort_range,
            "set_filter": self._set_filter,
            "set_conditional_formatting": self._set_conditional_formatting,
            "set_data_validation": self._set_data_validation,
            "create_pivot_sheet": self._create_pivot_sheet,
            "create_chart": self._create_chart,
            "add_technical_indicators": self._add_technical_indicators,
        }
        handler = handlers.get(action)
        if handler is None:
            raise SpreadsheetActionError(f"unknown spreadsheet action: {action!r}")
        extras = handler(state, payload)
        affected_sheets = sorted(
            str(sheet_id) for sheet_id in extras.pop("affected_sheets", []) if sheet_id
        )
        version = _bump_state_version(state)
        result = {
            "workspace_id": self._workspace_id,
            "applied_action": action,
            "affected_sheets": affected_sheets,
            "state_version": version,
            "warnings": extras.pop("warnings", []),
            **extras,
        }
        return SpreadsheetActionResult(state_json=state, result=result)

    def query(
        self, state_json: dict[str, Any] | None, query_input: dict[str, Any]
    ) -> dict[str, Any]:
        if not isinstance(query_input, dict):
            return {"error": "query payload must be an object"}
        action = str(query_input.get("action") or "").strip()
        try:
            validate_workbook_action_shape(query_input)
            state = normalize_workbook_bounds(state_json or {}, workbook_name=self._workbook_name)
            payload = _action_payload(query_input)
            if action == "list_sheets":
                return self._query_list_sheets(state)
            if action == "read_range":
                return self._query_read_range(state, payload)
            if action == "read_sheet_metadata":
                return self._query_sheet_metadata(state, payload)
            if action == "read_formulas":
                return self._query_formulas(state, payload)
            if action == "read_styles":
                return self._query_styles(state, payload)
            if action == "read_charts":
                return {"charts": _lodge_meta(state).get("charts", [])}
            if action == "read_analysis_summary":
                return self._query_analysis_summary(state)
        except SpreadsheetReadLimitError as exc:
            return {"error": str(exc), "code": "spreadsheet_read_limit"}
        except SpreadsheetActionError as exc:
            return {"error": str(exc)}
        return {"error": f"unknown spreadsheet query action: {action!r}"}


__all__ = [
    "SpreadsheetActionError",
    "SpreadsheetActionResult",
    "SpreadsheetWorkbookActionService",
]
