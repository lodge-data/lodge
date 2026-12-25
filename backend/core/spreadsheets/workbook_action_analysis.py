"""Analysis, chart, pivot, and axis actions for spreadsheet workbook state."""

# mypy: disable-error-code=attr-defined

from __future__ import annotations

import uuid
from typing import Any

from backend.core.spreadsheets.workbook_action_meta_helpers import (
    _lodge_meta,
    _number,
    _sanitize_chart_spec,
    _shift_columns,
    _shift_indexed_dict,
    _shift_ranges,
    _shift_rows,
    _unique_sheet_name,
)
from backend.core.spreadsheets.workbook_action_range_helpers import (
    _assert_bounds,
    _cell_data,
    _index,
    _nonempty_string,
    _normalize_cell,
    _positive_int,
    _range_from_payload,
    _row,
    _sheet,
    _sheet_id,
    _sheets,
)
from backend.core.spreadsheets.workbook_action_table_helpers import (
    _chart_spec_from_table,
    _indicator_formula,
    _range_to_table,
    _sheet_table,
    _technical_indicator_values,
)
from backend.core.spreadsheets.workbook_action_types import (
    _MAX_ACTION_CELLS,
    _MAX_ACTION_ROWS,
    SpreadsheetActionError,
)


class SpreadsheetWorkbookAnalysisActionsMixin:
    def _create_pivot_sheet(self, state: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
        source_sheet_id = _sheet_id(state, payload, key="source_sheet_id")
        table = _sheet_table(_sheet(state, source_sheet_id), payload.get("source_range"))
        group_by = [str(item) for item in payload.get("group_by", []) if str(item)]
        values = payload.get("values")
        if not group_by:
            raise SpreadsheetActionError("group_by must include at least one column")
        if not isinstance(values, list) or not values:
            raise SpreadsheetActionError("values must include at least one aggregate")
        for name in group_by:
            if name not in table["headers"]:
                raise SpreadsheetActionError(f"group_by column {name!r} not found")
        aggregates: list[dict[str, str]] = []
        for value in values:
            if not isinstance(value, dict):
                raise SpreadsheetActionError("aggregate values must be objects")
            column = _nonempty_string(value.get("column"), "column")
            agg = str(value.get("agg") or "sum").lower()
            if column not in table["headers"]:
                raise SpreadsheetActionError(f"aggregate column {column!r} not found")
            if agg not in {"sum", "avg", "min", "max", "count"}:
                raise SpreadsheetActionError(f"unsupported aggregate {agg!r}")
            aggregates.append({"column": column, "agg": agg})
        grouped: dict[tuple[Any, ...], list[dict[str, Any]]] = {}
        for row in table["rows"]:
            key = tuple(row.get(name) for name in group_by)
            grouped.setdefault(key, []).append(row)
        headers = group_by + [f"{item['agg']}_{item['column']}" for item in aggregates]
        if (
            len(grouped) + 1 > _MAX_ACTION_ROWS
            or (len(grouped) + 1) * len(headers) > _MAX_ACTION_CELLS
        ):
            raise SpreadsheetActionError("pivot result exceeds the workbook action size limit")
        rows = [headers]
        for key, group_rows in sorted(grouped.items(), key=lambda item: str(item[0])):
            out = list(key)
            for item in aggregates:
                series = [_number(row.get(item["column"])) for row in group_rows]
                numeric_series: list[float] = [value for value in series if value is not None]
                agg = item["agg"]
                if agg == "count":
                    out.append(len(group_rows))
                elif not numeric_series:
                    out.append(None)
                elif agg == "sum":
                    out.append(sum(numeric_series))
                elif agg == "avg":
                    out.append(sum(numeric_series) / len(numeric_series))
                elif agg == "min":
                    out.append(min(numeric_series))
                else:
                    out.append(max(numeric_series))
            rows.append(out)
        sheet_name = str(payload.get("sheet_name") or payload.get("name") or "Pivot")
        create_result = self._create_sheet(
            state,
            {"name": _unique_sheet_name(_sheets(state), sheet_name), "values": rows},
        )
        pivot_sheet_id = str(create_result["sheet_id"])
        meta = _lodge_meta(state)
        pivots = [item for item in meta.get("pivots", []) if isinstance(item, dict)]
        pivots.append(
            {
                "id": f"pivot-{uuid.uuid4().hex[:10]}",
                "source_sheet_id": source_sheet_id,
                "sheet_id": pivot_sheet_id,
                "group_by": group_by,
                "values": aggregates,
            }
        )
        meta["pivots"] = pivots
        return {
            "affected_sheets": {source_sheet_id, pivot_sheet_id},
            "pivot_sheet_id": pivot_sheet_id,
        }

    def _create_chart(self, state: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
        sheet_id = _sheet_id(state, payload)
        data_range = _range_from_payload(
            {"range": payload.get("data_range") or payload.get("range"), "sheet_id": sheet_id},
            default_sheet_id=sheet_id,
        )
        anchor_range = _range_from_payload(
            {"range": payload.get("anchor_range") or data_range, "sheet_id": sheet_id},
            default_sheet_id=sheet_id,
        )
        table = _range_to_table(_sheet(state, sheet_id), data_range)
        spec = payload.get("spec")
        if not isinstance(spec, dict):
            spec = _chart_spec_from_table(
                table,
                chart_type=str(payload.get("chart_type") or "line"),
                x_field=str(
                    payload.get("x_field") or (table["headers"][0] if table["headers"] else "")
                ),
                y_field=str(
                    payload.get("y_field")
                    or (table["headers"][1] if len(table["headers"]) > 1 else "")
                ),
                title=str(payload.get("title") or "Spreadsheet chart"),
                fields=payload,
            )
        if "mark" not in spec and "layer" not in spec:
            raise SpreadsheetActionError("chart spec must include mark or layer")
        spec.setdefault("$schema", "https://vega.github.io/schema/vega-lite/v5.json")
        safe_spec = _sanitize_chart_spec(spec)
        chart = {
            "id": str(payload.get("id") or f"chart-{uuid.uuid4().hex[:10]}"),
            "sheet_id": sheet_id,
            "anchor_range": anchor_range,
            "data_range": data_range,
            "spec": safe_spec,
            "title": str(payload.get("title") or spec.get("title") or "Chart")[:256],
        }
        meta = _lodge_meta(state)
        charts = [item for item in meta.get("charts", []) if isinstance(item, dict)]
        charts = [item for item in charts if item.get("id") != chart["id"]]
        charts.append(chart)
        meta["charts"] = charts
        return {"affected_sheets": {sheet_id}, "chart_id": chart["id"]}

    def _add_technical_indicators(
        self,
        state: dict[str, Any],
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        sheet_id = _sheet_id(state, payload)
        sheet = _sheet(state, sheet_id)
        table = _sheet_table(sheet, payload.get("source_range"))
        if not table["rows"]:
            raise SpreadsheetActionError("source sheet has no data rows")
        close_col = str(payload.get("close_column") or "Close")
        high_col = str(payload.get("high_column") or "High")
        low_col = str(payload.get("low_column") or "Low")
        volume_col = str(payload.get("volume_column") or "Volume")
        if close_col not in table["headers"]:
            raise SpreadsheetActionError(f"close column {close_col!r} not found")
        indicators = [str(item).lower() for item in payload.get("indicators", [])]
        if not indicators:
            indicators = ["sma", "ema", "rsi", "macd", "bollinger", "vwap"]
        if len(table["rows"]) + 1 > _MAX_ACTION_ROWS:
            raise SpreadsheetActionError("indicator result exceeds the workbook action size limit")
        values = _technical_indicator_values(
            table, indicators, close_col, high_col, low_col, volume_col
        )
        cell_data = _cell_data(sheet)
        raw_header = cell_data.get("0")
        header = raw_header if isinstance(raw_header, dict) else {}
        start_col = 0
        for key in header.keys():
            try:
                start_col = max(start_col, int(str(key)) + 1)
            except ValueError:
                continue
        close_idx = table["headers"].index(close_col)
        written_columns: list[str] = []
        for offset, column in enumerate(values["columns"]):
            col_idx = start_col + offset
            _assert_bounds(0, col_idx)
            _row(cell_data, 0)[str(col_idx)] = {"v": column}
            written_columns.append(column)
            for row_offset, cached in enumerate(values["rows"][column], start=1):
                row = _row(cell_data, row_offset)
                formula = _indicator_formula(column, row_offset, close_idx, col_idx, cached)
                row[str(col_idx)] = _normalize_cell({"f": formula, "v": cached})
                cell_data[str(row_offset)] = row
        sheet["cellData"] = cell_data
        meta = _lodge_meta(state)
        meta["technical_indicators"] = [
            *[item for item in meta.get("technical_indicators", []) if isinstance(item, dict)],
            {
                "id": f"indicators-{uuid.uuid4().hex[:10]}",
                "sheet_id": sheet_id,
                "columns": written_columns,
                "close_column": close_col,
            },
        ]
        return {"affected_sheets": {sheet_id}, "indicator_columns": written_columns}

    def _shift_axis(
        self,
        state: dict[str, Any],
        payload: dict[str, Any],
        *,
        axis: str,
        inserting: bool,
    ) -> dict[str, Any]:
        sheet_id = _sheet_id(state, payload)
        sheet = _sheet(state, sheet_id)
        index_key = "row" if axis == "row" else "column"
        index = _index(payload.get(index_key, payload.get("index")), index_key)
        count = _positive_int(payload.get("count", 1), "count")
        if count > _MAX_ACTION_ROWS:
            raise SpreadsheetActionError(f"{axis} count cap is {_MAX_ACTION_ROWS}")
        cell_data = _cell_data(sheet)
        if axis == "row":
            sheet["cellData"] = _shift_rows(cell_data, index, count, inserting=inserting)
            sheet["rowData"] = _shift_indexed_dict(sheet.get("rowData"), index, count, inserting)
        else:
            sheet["cellData"] = _shift_columns(cell_data, index, count, inserting=inserting)
            sheet["columnData"] = _shift_indexed_dict(
                sheet.get("columnData"), index, count, inserting
            )
        sheet["mergeData"] = _shift_ranges(sheet.get("mergeData"), axis, index, count, inserting)
        return {"affected_sheets": {sheet_id}, axis: index, "count": count}
