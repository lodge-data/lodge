"""Grid mutation actions for spreadsheet workbook state."""

# mypy: disable-error-code=attr-defined

from __future__ import annotations

import uuid
from typing import Any

from backend.core.spreadsheets.workbook import (
    DEFAULT_WORKSHEET_COLUMN_COUNT,
    DEFAULT_WORKSHEET_ROW_COUNT,
)
from backend.core.spreadsheets.workbook_action_meta_helpers import (
    _apply_conditional_style,
    _json_safe,
    _lodge_meta,
    _ranges_intersect,
    _remove_lodge_sheet_refs,
    _sort_value,
    _store_style,
    _unique_sheet_id,
)
from backend.core.spreadsheets.workbook_action_range_helpers import (
    _assert_bounds,
    _cell_data,
    _cell_matrix_from_values,
    _index,
    _iter_range,
    _nonempty_string,
    _normalize_cell,
    _optional_index,
    _positive_int,
    _positive_number,
    _range_from_payload,
    _row,
    _sheet,
    _sheet_id,
    _sheet_order,
    _sheets,
)
from backend.core.spreadsheets.workbook_action_types import (
    _MAX_ACTION_CELLS,
    _MAX_ACTION_ROWS,
    _MAX_ACTION_SHEETS,
    SpreadsheetActionError,
)


class SpreadsheetWorkbookGridActionsMixin:
    def _write_cells(self, state: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
        patch = payload.get("patch")
        if not isinstance(patch, dict):
            raise SpreadsheetActionError("patch must be an object keyed by sheet_id")
        if len(patch) > _MAX_ACTION_SHEETS:
            raise SpreadsheetActionError(
                f"patch covers too many sheets; cap is {_MAX_ACTION_SHEETS}"
            )
        affected: set[str] = set()
        cells_written = 0
        for raw_sheet_id, sheet_patch in patch.items():
            sheet_id = str(raw_sheet_id)
            sheet = _sheet(state, sheet_id)
            if not isinstance(sheet_patch, dict):
                raise SpreadsheetActionError(f"patch for sheet {sheet_id!r} must be an object")
            if len(sheet_patch) > _MAX_ACTION_ROWS:
                raise SpreadsheetActionError(f"sheet {sheet_id!r} patch exceeds row cap")
            cell_data = _cell_data(sheet)
            for row_key, row_patch in sheet_patch.items():
                row = _index(row_key, "row")
                if row >= DEFAULT_WORKSHEET_ROW_COUNT:
                    raise SpreadsheetActionError("row index exceeds Excel-compatible limit")
                if not isinstance(row_patch, dict):
                    raise SpreadsheetActionError(f"row {row_key!r} patch must be an object")
                row_data = _row(cell_data, row)
                for col_key, value in row_patch.items():
                    col = _index(col_key, "column")
                    if col >= DEFAULT_WORKSHEET_COLUMN_COUNT:
                        raise SpreadsheetActionError("column index exceeds Excel-compatible limit")
                    row_data[str(col)] = _normalize_cell(value)
                    cells_written += 1
                    if cells_written > _MAX_ACTION_CELLS:
                        raise SpreadsheetActionError(f"cell write cap is {_MAX_ACTION_CELLS}")
                if row_data:
                    cell_data[str(row)] = row_data
            sheet["cellData"] = cell_data
            affected.add(sheet_id)
        return {"affected_sheets": affected, "applied_sheets": sorted(affected)}

    def _create_sheet(self, state: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
        name = _nonempty_string(payload.get("name"), "name")
        sheets = _sheets(state)
        if len(sheets) >= _MAX_ACTION_SHEETS:
            raise SpreadsheetActionError(f"workbook sheet cap is {_MAX_ACTION_SHEETS}")
        if any(
            str(sheet.get("name")) == name for sheet in sheets.values() if isinstance(sheet, dict)
        ):
            raise SpreadsheetActionError(f"sheet name {name!r} already exists")
        sheet_id = str(payload.get("sheet_id") or _unique_sheet_id(sheets, name))
        if sheet_id in sheets:
            raise SpreadsheetActionError(f"sheet_id {sheet_id!r} already exists")
        cell_data = _cell_matrix_from_values(payload.get("values", []))
        sheets[sheet_id] = {
            "id": sheet_id,
            "name": name,
            "rowCount": DEFAULT_WORKSHEET_ROW_COUNT,
            "columnCount": DEFAULT_WORKSHEET_COLUMN_COUNT,
            "cellData": cell_data,
            "mergeData": [],
            "rowData": {},
            "columnData": {},
        }
        order = _sheet_order(state)
        index = _optional_index(payload.get("index"))
        if index is None or index >= len(order):
            order.append(sheet_id)
        else:
            order.insert(index, sheet_id)
        state["sheets"] = sheets
        state["sheetOrder"] = order
        return {"affected_sheets": {sheet_id}, "sheet_id": sheet_id}

    def _rename_sheet(self, state: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
        sheet_id = _sheet_id(state, payload)
        name = _nonempty_string(payload.get("name"), "name")
        for existing_id, sheet in _sheets(state).items():
            if existing_id != sheet_id and isinstance(sheet, dict) and sheet.get("name") == name:
                raise SpreadsheetActionError(f"sheet name {name!r} already exists")
        _sheet(state, sheet_id)["name"] = name
        return {"affected_sheets": {sheet_id}, "sheet_id": sheet_id}

    def _delete_sheet(self, state: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
        sheet_id = _sheet_id(state, payload)
        sheets = _sheets(state)
        if len(sheets) <= 1:
            raise SpreadsheetActionError("cannot delete the last sheet")
        sheets.pop(sheet_id, None)
        state["sheetOrder"] = [sid for sid in _sheet_order(state) if sid != sheet_id]
        _remove_lodge_sheet_refs(state, sheet_id)
        return {"affected_sheets": {sheet_id}, "sheet_id": sheet_id}

    def _write_range(self, state: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
        sheet_id = _sheet_id(state, payload)
        sheet = _sheet(state, sheet_id)
        range_spec = _range_from_payload(payload, default_sheet_id=sheet_id, require_end=False)
        values = payload.get("values")
        cells = payload.get("cells")
        if values is None and cells is None:
            raise SpreadsheetActionError("values or cells is required")
        matrix = cells if cells is not None else values
        if not isinstance(matrix, list):
            raise SpreadsheetActionError("values must be a two-dimensional array")
        if len(matrix) > _MAX_ACTION_ROWS:
            raise SpreadsheetActionError(f"row write cap is {_MAX_ACTION_ROWS}")
        cell_data = _cell_data(sheet)
        written = 0
        for row_offset, row_values in enumerate(matrix):
            if not isinstance(row_values, list):
                raise SpreadsheetActionError("values must be a two-dimensional array")
            row_idx = range_spec["startRow"] + row_offset
            _assert_bounds(row_idx, range_spec["startColumn"])
            row_data = _row(cell_data, row_idx)
            for col_offset, value in enumerate(row_values):
                col_idx = range_spec["startColumn"] + col_offset
                _assert_bounds(row_idx, col_idx)
                row_data[str(col_idx)] = _normalize_cell(value)
                written += 1
                if written > _MAX_ACTION_CELLS:
                    raise SpreadsheetActionError(f"cell write cap is {_MAX_ACTION_CELLS}")
            cell_data[str(row_idx)] = row_data
        sheet["cellData"] = cell_data
        return {"affected_sheets": {sheet_id}, "cell_count": written}

    def _clear_range(self, state: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
        sheet_id = _sheet_id(state, payload)
        sheet = _sheet(state, sheet_id)
        range_spec = _range_from_payload(payload, default_sheet_id=sheet_id)
        mode = str(payload.get("mode") or "contents").strip()
        cleared = 0
        cell_data = _cell_data(sheet)
        for row_idx, col_idx in _iter_range(range_spec):
            row = cell_data.get(str(row_idx))
            if not isinstance(row, dict) or str(col_idx) not in row:
                continue
            if mode == "format":
                cell = dict(row[str(col_idx)]) if isinstance(row[str(col_idx)], dict) else {}
                cell.pop("s", None)
                row[str(col_idx)] = cell
            else:
                row.pop(str(col_idx), None)
            cleared += 1
            if not row:
                cell_data.pop(str(row_idx), None)
        sheet["cellData"] = cell_data
        return {"affected_sheets": {sheet_id}, "cell_count": cleared}

    def _insert_rows(self, state: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
        return self._shift_axis(state, payload, axis="row", inserting=True)

    def _delete_rows(self, state: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
        return self._shift_axis(state, payload, axis="row", inserting=False)

    def _insert_columns(self, state: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
        return self._shift_axis(state, payload, axis="column", inserting=True)

    def _delete_columns(self, state: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
        return self._shift_axis(state, payload, axis="column", inserting=False)

    def _format_range(self, state: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
        sheet_id = _sheet_id(state, payload)
        sheet = _sheet(state, sheet_id)
        range_spec = _range_from_payload(payload, default_sheet_id=sheet_id)
        style_id = _store_style(state, payload.get("style"))
        cell_data = _cell_data(sheet)
        count = 0
        for row_idx, col_idx in _iter_range(range_spec):
            row = _row(cell_data, row_idx)
            cell = dict(row.get(str(col_idx)) or {})
            cell["s"] = style_id
            row[str(col_idx)] = cell
            cell_data[str(row_idx)] = row
            count += 1
        sheet["cellData"] = cell_data
        return {"affected_sheets": {sheet_id}, "style_id": style_id, "cell_count": count}

    def _set_column_widths(self, state: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
        sheet_id = _sheet_id(state, payload)
        sheet = _sheet(state, sheet_id)
        width = _positive_number(payload.get("width"), "width")
        start = _index(payload.get("start_column", payload.get("column", 0)), "start_column")
        count = _positive_int(payload.get("count", 1), "count")
        if start + count > DEFAULT_WORKSHEET_COLUMN_COUNT:
            raise SpreadsheetActionError("column width range exceeds Excel-compatible limit")
        column_data = dict(sheet.get("columnData") or {})
        for col_idx in range(start, start + count):
            entry = dict(column_data.get(str(col_idx)) or {})
            entry["w"] = width
            column_data[str(col_idx)] = entry
        sheet["columnData"] = column_data
        return {"affected_sheets": {sheet_id}, "columns": [start, start + count - 1]}

    def _freeze_panes(self, state: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
        sheet_id = _sheet_id(state, payload)
        row_count = _index(payload.get("rows", payload.get("y_split", 0)), "rows")
        col_count = _index(payload.get("columns", payload.get("x_split", 0)), "columns")
        _sheet(state, sheet_id)["freeze"] = {
            "xSplit": col_count,
            "ySplit": row_count,
            "startRow": row_count,
            "startColumn": col_count,
        }
        return {"affected_sheets": {sheet_id}, "freeze": _sheet(state, sheet_id)["freeze"]}

    def _merge_cells(self, state: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
        sheet_id = _sheet_id(state, payload)
        sheet = _sheet(state, sheet_id)
        range_spec = _range_from_payload(payload, default_sheet_id=sheet_id)
        merge = {
            "startRow": range_spec["startRow"],
            "endRow": range_spec["endRow"],
            "startColumn": range_spec["startColumn"],
            "endColumn": range_spec["endColumn"],
        }
        merge_data = [item for item in sheet.get("mergeData") or [] if isinstance(item, dict)]
        if str(payload.get("mode") or "merge") == "unmerge":
            sheet["mergeData"] = [item for item in merge_data if not _ranges_intersect(item, merge)]
            return {"affected_sheets": {sheet_id}, "mergeData": sheet["mergeData"]}
        if merge["startRow"] == merge["endRow"] and merge["startColumn"] == merge["endColumn"]:
            raise SpreadsheetActionError("merge range must cover more than one cell")
        if any(_ranges_intersect(existing, merge) for existing in merge_data):
            raise SpreadsheetActionError("merge range overlaps an existing merge")
        merge_data.append(merge)
        sheet["mergeData"] = merge_data
        return {"affected_sheets": {sheet_id}, "merge": merge}

    def _set_formulas(self, state: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
        sheet_id = _sheet_id(state, payload)
        formulas = payload.get("formulas")
        cached = payload.get("cached_values", payload.get("values"))
        if formulas is None:
            raise SpreadsheetActionError("formulas is required")
        if cached is None:
            raise SpreadsheetActionError("cached_values is required for formulas")
        range_spec = _range_from_payload(payload, default_sheet_id=sheet_id, require_end=False)
        if not isinstance(formulas, list) or not isinstance(cached, list):
            raise SpreadsheetActionError(
                "formulas and cached_values must be two-dimensional arrays"
            )
        if len(formulas) != len(cached):
            raise SpreadsheetActionError("formulas and cached_values row counts must match")
        sheet = _sheet(state, sheet_id)
        cell_data = _cell_data(sheet)
        count = 0
        for row_offset, formula_row in enumerate(formulas):
            cached_row = cached[row_offset]
            if not isinstance(formula_row, list) or not isinstance(cached_row, list):
                raise SpreadsheetActionError(
                    "formulas and cached_values must be two-dimensional arrays"
                )
            if len(formula_row) != len(cached_row):
                raise SpreadsheetActionError("formula and cached rows must have equal widths")
            row_idx = range_spec["startRow"] + row_offset
            row = _row(cell_data, row_idx)
            for col_offset, formula in enumerate(formula_row):
                col_idx = range_spec["startColumn"] + col_offset
                row[str(col_idx)] = _normalize_cell({"f": formula, "v": cached_row[col_offset]})
                count += 1
            cell_data[str(row_idx)] = row
        sheet["cellData"] = cell_data
        return {"affected_sheets": {sheet_id}, "formula_count": count}

    def _sort_range(self, state: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
        sheet_id = _sheet_id(state, payload)
        sheet = _sheet(state, sheet_id)
        range_spec = _range_from_payload(payload, default_sheet_id=sheet_id)
        sort_column = _index(payload.get("sort_column", payload.get("column")), "sort_column")
        descending = bool(payload.get("descending", False))
        has_header = bool(payload.get("has_header", True))
        if sort_column < range_spec["startColumn"] or sort_column > range_spec["endColumn"]:
            raise SpreadsheetActionError("sort_column must be inside the range")
        cell_data = _cell_data(sheet)
        first_data_row = range_spec["startRow"] + (1 if has_header else 0)
        rows = []
        for row_idx in range(first_data_row, range_spec["endRow"] + 1):
            raw_row = cell_data.get(str(row_idx))
            row = raw_row if isinstance(raw_row, dict) else {}
            rows.append(
                (
                    row_idx,
                    {
                        str(c): row.get(str(c))
                        for c in range(range_spec["startColumn"], range_spec["endColumn"] + 1)
                    },
                )
            )
        rows.sort(key=lambda item: _sort_value(item[1].get(str(sort_column))), reverse=descending)
        for target_idx, (_, row_values) in zip(
            range(first_data_row, range_spec["endRow"] + 1), rows
        ):
            row = _row(cell_data, target_idx)
            for col_idx in range(range_spec["startColumn"], range_spec["endColumn"] + 1):
                value = row_values.get(str(col_idx))
                if value is None:
                    row.pop(str(col_idx), None)
                else:
                    row[str(col_idx)] = value
            cell_data[str(target_idx)] = row
        sheet["cellData"] = cell_data
        return {
            "affected_sheets": {sheet_id},
            "warnings": ["formula references are not rewritten by sort_range"],
        }

    def _set_filter(self, state: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
        sheet_id = _sheet_id(state, payload)
        range_spec = _range_from_payload(payload, default_sheet_id=sheet_id)
        meta = _lodge_meta(state)
        filters = [item for item in meta.get("filters", []) if isinstance(item, dict)]
        filters = [item for item in filters if item.get("sheet_id") != sheet_id]
        filters.append(
            {
                "id": str(payload.get("id") or f"filter-{sheet_id}"),
                "sheet_id": sheet_id,
                "range": range_spec,
                "criteria": _json_safe(payload.get("criteria", {}), "criteria", max_bytes=16_384),
            }
        )
        meta["filters"] = filters
        return {"affected_sheets": {sheet_id}, "filter_id": filters[-1]["id"]}

    def _set_conditional_formatting(
        self,
        state: dict[str, Any],
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        sheet_id = _sheet_id(state, payload)
        range_spec = _range_from_payload(payload, default_sheet_id=sheet_id)
        kind = str(payload.get("kind") or payload.get("operator") or "greater_than")
        style_id = _store_style(state, payload.get("style"))
        rule = {
            "id": str(payload.get("id") or f"cf-{uuid.uuid4().hex[:10]}"),
            "sheet_id": sheet_id,
            "range": range_spec,
            "kind": kind,
            "value": payload.get("value"),
            "style_id": style_id,
        }
        meta = _lodge_meta(state)
        rules = [item for item in meta.get("conditional_formats", []) if isinstance(item, dict)]
        rules = [item for item in rules if item.get("id") != rule["id"]]
        rules.append(rule)
        meta["conditional_formats"] = rules
        applied = _apply_conditional_style(state, rule)
        return {"affected_sheets": {sheet_id}, "rule_id": rule["id"], "applied_cells": applied}

    def _set_data_validation(
        self, state: dict[str, Any], payload: dict[str, Any]
    ) -> dict[str, Any]:
        sheet_id = _sheet_id(state, payload)
        range_spec = _range_from_payload(payload, default_sheet_id=sheet_id)
        rule = {
            "id": str(payload.get("id") or f"validation-{uuid.uuid4().hex[:10]}"),
            "sheet_id": sheet_id,
            "range": range_spec,
            "kind": str(payload.get("kind") or "list"),
            "values": _json_safe(payload.get("values", []), "values", max_bytes=16_384),
            "allow_blank": bool(payload.get("allow_blank", True)),
        }
        meta = _lodge_meta(state)
        rules = [item for item in meta.get("data_validations", []) if isinstance(item, dict)]
        rules = [item for item in rules if item.get("id") != rule["id"]]
        rules.append(rule)
        meta["data_validations"] = rules
        return {"affected_sheets": {sheet_id}, "validation_id": rule["id"]}
