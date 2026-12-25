"""Read-only query actions for spreadsheet workbook state."""

from __future__ import annotations

from collections.abc import Iterator
from itertools import islice
from typing import Any

from backend.core.spreadsheets.workbook_action_budget import _inspection_page
from backend.core.spreadsheets.workbook_action_meta_helpers import _cell_display_value, _lodge_meta
from backend.core.spreadsheets.workbook_action_range_helpers import (
    _cell_data,
    _optional_sheet_id,
    _range_from_payload,
    _sheet,
    _sheet_id,
    _sheet_order,
    _sheets,
)
from backend.core.spreadsheets.workbook_action_types import SpreadsheetReadLimitError


def _inspection_cells(
    state: dict[str, Any], sheet_id: str | None, *, formulas: bool
) -> Iterator[dict[str, Any]]:
    for current_sheet_id, sheet in _sheets(state).items():
        if sheet_id and current_sheet_id != sheet_id:
            continue
        cell_data = sheet.get("cellData")
        if not isinstance(cell_data, dict):
            continue
        for row_key, row in cell_data.items():
            if not isinstance(row, dict):
                continue
            for col_key, cell in row.items():
                if not isinstance(cell, dict):
                    continue
                if formulas and isinstance(cell.get("f"), str):
                    yield {
                        "sheet_id": current_sheet_id,
                        "row": int(row_key),
                        "column": int(col_key),
                        "formula": cell["f"],
                        "value": cell.get("v"),
                    }
                elif not formulas and cell.get("s") is not None:
                    yield {
                        "sheet_id": current_sheet_id,
                        "row": int(row_key),
                        "column": int(col_key),
                        "style_id": cell.get("s"),
                    }


def _inspection_result(
    state: dict[str, Any], payload: dict[str, Any], *, formulas: bool
) -> dict[str, Any]:
    size, offset, explicit = _inspection_page(payload)
    cells = _inspection_cells(state, _optional_sheet_id(state, payload), formulas=formulas)
    page = list(islice(cells, offset, offset + size + 1))
    has_more = len(page) > size
    if has_more and not explicit:
        raise SpreadsheetReadLimitError(
            "Too many matching cells. Use page_size and offset to read them in pages."
        )
    key = "formulas" if formulas else "styled_cells"
    result: dict[str, Any] = {key: page[:size]}
    if explicit:
        result["next_offset"] = offset + size if has_more else None
    if not formulas:
        result["styles"] = state.get("styles") or {}
    return result


class SpreadsheetWorkbookQueryActionsMixin:
    def _query_list_sheets(self, state: dict[str, Any]) -> dict[str, Any]:
        sheets = _sheets(state)
        return {
            "sheets": [
                {
                    "id": sheet_id,
                    "name": sheet.get("name") or sheet_id,
                    "index": index,
                    "rowCount": sheet.get("rowCount"),
                    "columnCount": sheet.get("columnCount"),
                }
                for index, sheet_id in enumerate(_sheet_order(state))
                if isinstance((sheet := sheets.get(sheet_id)), dict)
            ]
        }

    def _query_read_range(self, state: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
        sheet_id = _sheet_id(state, payload)
        range_spec = _range_from_payload(payload, default_sheet_id=sheet_id)
        sheet = _sheet(state, sheet_id)
        rows: list[list[Any]] = []
        cells: list[list[Any]] = []
        cell_data = _cell_data(sheet)
        for row_idx in range(range_spec["startRow"], range_spec["endRow"] + 1):
            row_values = []
            row_cells = []
            raw_row = cell_data.get(str(row_idx))
            row = raw_row if isinstance(raw_row, dict) else {}
            for col_idx in range(range_spec["startColumn"], range_spec["endColumn"] + 1):
                cell = row.get(str(col_idx)) if isinstance(row, dict) else None
                row_cells.append(cell)
                row_values.append(_cell_display_value(cell))
            rows.append(row_values)
            cells.append(row_cells)
        return {"sheet_id": sheet_id, "range": range_spec, "values": rows, "cells": cells}

    def _query_sheet_metadata(
        self, state: dict[str, Any], payload: dict[str, Any]
    ) -> dict[str, Any]:
        sheet_id = _sheet_id(state, payload)
        sheet = {k: v for k, v in _sheet(state, sheet_id).items() if k != "cellData"}
        return {"sheet_id": sheet_id, "metadata": sheet}

    def _query_formulas(self, state: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
        return _inspection_result(state, payload, formulas=True)

    def _query_styles(self, state: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
        return _inspection_result(state, payload, formulas=False)

    def _query_analysis_summary(self, state: dict[str, Any]) -> dict[str, Any]:
        meta = _lodge_meta(state)
        formula_count = sum(
            1
            for sheet in _sheets(state).values()
            for row in _cell_data(sheet).values()
            if isinstance(row, dict)
            for cell in row.values()
            if isinstance(cell, dict) and isinstance(cell.get("f"), str)
        )
        return {
            "sheet_count": len(_sheets(state)),
            "formula_count": formula_count,
            "chart_count": len(
                meta.get("charts", []) if isinstance(meta.get("charts"), list) else []
            ),
            "pivot_count": len(
                meta.get("pivots", []) if isinstance(meta.get("pivots"), list) else []
            ),
            "technical_indicator_count": len(
                meta.get("technical_indicators", [])
                if isinstance(meta.get("technical_indicators"), list)
                else []
            ),
            "filter_count": len(
                meta.get("filters", []) if isinstance(meta.get("filters"), list) else []
            ),
            "conditional_format_count": len(
                meta.get("conditional_formats", [])
                if isinstance(meta.get("conditional_formats"), list)
                else []
            ),
            "data_validation_count": len(
                meta.get("data_validations", [])
                if isinstance(meta.get("data_validations"), list)
                else []
            ),
        }
