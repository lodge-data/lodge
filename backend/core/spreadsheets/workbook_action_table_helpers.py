"""Table, chart, and technical-analysis helpers for workbook actions."""

from __future__ import annotations

import math
from typing import Any

from backend.core.spreadsheets.workbook_action_meta_helpers import _cell_display_value
from backend.core.spreadsheets.workbook_action_range_helpers import (
    _cell_data,
    _index,
    _range_from_payload,
)
from backend.core.spreadsheets.workbook_action_types import SpreadsheetActionError, WorkbookRange


def _sheet_table(sheet: dict[str, Any], raw_range: Any = None) -> dict[str, Any]:
    if raw_range is None:
        cell_data = _cell_data(sheet)
        max_row = max((_index(key, "row") for key in cell_data.keys()), default=0)
        max_col = 0
        for row in cell_data.values():
            if isinstance(row, dict):
                max_col = max(
                    max_col, max((_index(key, "column") for key in row.keys()), default=0)
                )
        range_spec: WorkbookRange = {
            "sheetId": str(sheet.get("id") or ""),
            "startRow": 0,
            "startColumn": 0,
            "endRow": max_row,
            "endColumn": max_col,
        }
        _range_from_payload({"range": range_spec}, default_sheet_id=range_spec["sheetId"])
    else:
        range_spec = _range_from_payload(
            {"range": raw_range}, default_sheet_id=str(sheet.get("id") or "")
        )
    return _range_to_table(sheet, range_spec)


def _range_to_table(sheet: dict[str, Any], range_spec: WorkbookRange) -> dict[str, Any]:
    cell_data = _cell_data(sheet)
    header_row = cell_data.get(str(range_spec["startRow"]))
    if not isinstance(header_row, dict):
        raise SpreadsheetActionError("range must include a header row")
    headers = []
    for col_idx in range(int(range_spec["startColumn"]), int(range_spec["endColumn"]) + 1):
        header = _cell_display_value(header_row.get(str(col_idx)))
        headers.append(str(header or f"column_{col_idx}"))
    rows: list[dict[str, Any]] = []
    for row_idx in range(int(range_spec["startRow"]) + 1, int(range_spec["endRow"]) + 1):
        row = cell_data.get(str(row_idx)) if isinstance(cell_data.get(str(row_idx)), dict) else {}
        out = {}
        for offset, col_idx in enumerate(
            range(int(range_spec["startColumn"]), int(range_spec["endColumn"]) + 1)
        ):
            out[headers[offset]] = (
                _cell_display_value(row.get(str(col_idx))) if isinstance(row, dict) else None
            )
        rows.append(out)
    return {"headers": headers, "rows": rows, "range": range_spec}


def _chart_spec_from_table(
    table: dict[str, Any],
    *,
    chart_type: str,
    x_field: str,
    y_field: str,
    title: str,
    fields: dict[str, Any],
) -> dict[str, Any]:
    data = {"values": table["rows"][:500]}
    if chart_type == "candlestick":
        date_field = str(fields.get("date_field") or x_field)
        open_field = str(fields.get("open_field") or "Open")
        high_field = str(fields.get("high_field") or "High")
        low_field = str(fields.get("low_field") or "Low")
        close_field = str(fields.get("close_field") or "Close")
        return {
            "$schema": "https://vega.github.io/schema/vega-lite/v5.json",
            "data": data,
            "title": title,
            "layer": [
                {
                    "mark": "rule",
                    "encoding": {
                        "x": {"field": date_field, "type": "ordinal"},
                        "y": {"field": low_field, "type": "quantitative"},
                        "y2": {"field": high_field},
                    },
                },
                {
                    "mark": "bar",
                    "encoding": {
                        "x": {"field": date_field, "type": "ordinal"},
                        "y": {"field": open_field, "type": "quantitative"},
                        "y2": {"field": close_field},
                        "color": {
                            "condition": {
                                "test": f"datum.{open_field} <= datum.{close_field}",
                                "value": "#16a34a",
                            },
                            "value": "#dc2626",
                        },
                    },
                },
            ],
        }
    mark_map = {"bar": "bar", "line": "line", "scatter": "point", "area": "area"}
    return {
        "$schema": "https://vega.github.io/schema/vega-lite/v5.json",
        "data": data,
        "mark": mark_map.get(chart_type, "line"),
        "title": title,
        "encoding": {
            "x": {"field": x_field, "type": "nominal"},
            "y": {"field": y_field, "type": "quantitative"},
        },
        "width": "container",
        "height": 220,
    }


def _technical_indicator_values(
    table: dict[str, Any],
    indicators: list[str],
    close_col: str,
    high_col: str,
    low_col: str,
    volume_col: str,
) -> dict[str, Any]:
    import pandas as pd

    frame = pd.DataFrame(table["rows"])
    close = pd.to_numeric(frame[close_col], errors="coerce")
    columns: dict[str, list[Any]] = {}
    if "sma" in indicators:
        columns["SMA_7"] = _series_values(close.rolling(window=7, min_periods=1).mean())
    if "ema" in indicators:
        columns["EMA_12"] = _series_values(close.ewm(span=12, adjust=False).mean())
    if "rsi" in indicators:
        delta = close.diff()
        gain = delta.clip(lower=0).rolling(window=14, min_periods=1).mean()
        loss = (-delta.clip(upper=0)).rolling(window=14, min_periods=1).mean()
        rs = gain / loss.replace(0, math.nan)
        columns["RSI_14"] = _series_values(100 - (100 / (1 + rs)))
    if "macd" in indicators:
        macd = close.ewm(span=12, adjust=False).mean() - close.ewm(span=26, adjust=False).mean()
        signal = macd.ewm(span=9, adjust=False).mean()
        columns["MACD"] = _series_values(macd)
        columns["MACD_signal"] = _series_values(signal)
    if "bollinger" in indicators:
        middle = close.rolling(window=20, min_periods=1).mean()
        std = close.rolling(window=20, min_periods=1).std(ddof=0).fillna(0)
        columns["BOLL_middle_20"] = _series_values(middle)
        columns["BOLL_upper_20"] = _series_values(middle + 2 * std)
        columns["BOLL_lower_20"] = _series_values(middle - 2 * std)
    if "vwap" in indicators and {high_col, low_col, volume_col}.issubset(frame.columns):
        high = pd.to_numeric(frame[high_col], errors="coerce")
        low = pd.to_numeric(frame[low_col], errors="coerce")
        volume = pd.to_numeric(frame[volume_col], errors="coerce")
        typical = (high + low + close) / 3
        columns["VWAP"] = _series_values((typical * volume).cumsum() / volume.cumsum())
    return {"columns": list(columns.keys()), "rows": columns}


def _series_values(series: Any) -> list[Any]:
    values: list[Any] = []
    for value in series.tolist():
        if value is None or (isinstance(value, float) and (math.isnan(value) or math.isinf(value))):
            values.append(None)
        else:
            values.append(round(float(value), 6))
    return values


def _indicator_formula(
    column: str,
    row_offset: int,
    close_idx: int,
    indicator_col_idx: int,
    cached: Any,
) -> str:
    row_number = row_offset + 1
    close_ref = f"{_column_name(close_idx)}{row_number}"
    this_ref = _column_name(indicator_col_idx)
    if column == "SMA_7":
        start = max(2, row_number - 6)
        return f"=AVERAGE({close_ref.replace(str(row_number), str(start))}:{close_ref})"
    if column == "EMA_12" and row_offset > 1:
        previous = f"{this_ref}{row_number - 1}"
        return f"=({close_ref}*0.153846)+({previous}*0.846154)"
    if column == "EMA_12":
        return f"={close_ref}"
    if column.startswith("BOLL_middle"):
        start = max(2, row_number - 19)
        return f"=AVERAGE({_column_name(close_idx)}{start}:{close_ref})"
    if column.startswith("BOLL_upper"):
        start = max(2, row_number - 19)
        source_range = f"{_column_name(close_idx)}{start}:{close_ref}"
        return f"=AVERAGE({source_range})+2*STDEV.P({source_range})"
    if column.startswith("BOLL_lower"):
        start = max(2, row_number - 19)
        source_range = f"{_column_name(close_idx)}{start}:{close_ref}"
        return f"=AVERAGE({source_range})-2*STDEV.P({source_range})"
    return f"={cached if cached is not None else 'NA()'}"


def _column_name(column: int) -> str:
    value = column + 1
    label = ""
    while value > 0:
        value, remainder = divmod(value - 1, 26)
        label = chr(65 + remainder) + label
    return label
