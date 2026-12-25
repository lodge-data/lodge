"""Unit tests for validated spreadsheet workbook actions."""

from __future__ import annotations

import pytest

from backend.core.spreadsheets.workbook_actions import (
    SpreadsheetActionError,
    SpreadsheetWorkbookActionService,
)


def _service() -> SpreadsheetWorkbookActionService:
    return SpreadsheetWorkbookActionService(workspace_id="ws-test", workbook_name="Analysis")


def _stock_workbook() -> dict:
    headers = ["Date", "Ticker", "Open", "High", "Low", "Close", "Volume"]
    rows = [
        ["2026-01-01", "BTC", 100, 110, 95, 108, 1000],
        ["2026-01-02", "BTC", 108, 116, 104, 112, 1200],
        ["2026-01-03", "ETH", 50, 55, 49, 52, 800],
        ["2026-01-04", "ETH", 52, 58, 51, 56, 900],
    ]
    cell_data = {
        str(row_index): {str(col_index): {"v": value} for col_index, value in enumerate(row_values)}
        for row_index, row_values in enumerate([headers, *rows])
    }
    return {
        "id": "workbook-1",
        "name": "Analysis",
        "sheetOrder": ["prices"],
        "sheets": {
            "prices": {
                "id": "prices",
                "name": "Prices",
                "cellData": cell_data,
                "rowData": {},
                "columnData": {},
                "mergeData": [],
            }
        },
    }


@pytest.mark.parametrize(
    ("range_value", "error"),
    [
        ("A1:A100001", "cell cap"),
        ("A1:Z2000000", "row index"),
        ("XFE1", "column index"),
        ({"startRow": 0, "endRow": 100000, "startColumn": 0, "endColumn": 0}, "cell cap"),
    ],
)
def test_ranges_enforce_same_limits_for_reads_and_writes(range_value, error) -> None:
    query = {"action": "read_range", "sheet_id": "prices", "range": range_value}
    assert error in _service().query(_stock_workbook(), query)["error"]
    with pytest.raises(SpreadsheetActionError, match=error):
        _service().apply(
            _stock_workbook(), {"action": "clear_range", "sheet_id": "prices", "range": range_value}
        )


def test_a1_ranges_accept_grid_edge_and_reversed_small_range() -> None:
    service = _service()
    state = _stock_workbook()
    edge = service.query(
        state, {"action": "read_range", "sheet_id": "prices", "range": "XFD1048576"}
    )
    assert edge["values"] == [[None]]
    assert service.query(state, {"action": "read_range", "sheet_id": "prices", "range": "B1:A1"})[
        "values"
    ] == [["Date", "Ticker"]]


def test_sheet_management_actions_update_order_and_names() -> None:
    created = _service().apply(
        _stock_workbook(),
        {"action": "create_sheet", "name": "BTC analysis"},
    )
    sheet_id = created.result["sheet_id"]
    assert sheet_id in created.state_json["sheetOrder"]

    renamed = _service().apply(
        created.state_json,
        {"action": "rename_sheet", "sheet_id": sheet_id, "name": "Bitcoin"},
    )
    assert renamed.state_json["sheets"][sheet_id]["name"] == "Bitcoin"

    deleted = _service().apply(
        renamed.state_json,
        {"action": "delete_sheet", "sheet_id": sheet_id},
    )
    assert sheet_id not in deleted.state_json["sheets"]
    assert sheet_id not in deleted.state_json["sheetOrder"]


def test_write_range_and_formula_cached_values_are_queryable() -> None:
    service = _service()
    written = service.apply(
        _stock_workbook(),
        {
            "action": "write_range",
            "sheet_id": "prices",
            "range": "H1:H2",
            "values": [["Daily Change"], [4]],
        },
    )
    formulated = service.apply(
        written.state_json,
        {
            "action": "set_formulas",
            "sheet_id": "prices",
            "range": "H3",
            "formulas": [["=F3-C3"]],
            "cached_values": [[4]],
        },
    )

    read = service.query(
        formulated.state_json,
        {"action": "read_range", "sheet_id": "prices", "range": "H1:H3"},
    )
    assert read["values"] == [["Daily Change"], [4], [4]]
    formulas = service.query(
        formulated.state_json,
        {"action": "read_formulas", "sheet_id": "prices"},
    )
    assert formulas["formulas"][0]["formula"] == "=F3-C3"


def test_formula_without_cached_value_is_rejected() -> None:
    with pytest.raises(SpreadsheetActionError, match="cached"):
        _service().apply(
            _stock_workbook(),
            {
                "action": "write_range",
                "sheet_id": "prices",
                "range": "H2",
                "values": [[{"f": "=F2-C2"}]],
            },
        )


def test_layout_formatting_validation_and_merge_actions() -> None:
    service = _service()
    state = _stock_workbook()
    for action_input in [
        {
            "action": "format_range",
            "sheet_id": "prices",
            "range": "A1:G1",
            "style": {"bg": {"rgb": "#111827"}, "cl": {"rgb": "#ffffff"}, "bl": 1},
        },
        {
            "action": "set_column_widths",
            "sheet_id": "prices",
            "start_column": 0,
            "count": 2,
            "width": 160,
        },
        {"action": "freeze_panes", "sheet_id": "prices", "rows": 1, "columns": 1},
        {"action": "merge_cells", "sheet_id": "prices", "range": "A6:B6"},
        {
            "action": "set_filter",
            "sheet_id": "prices",
            "range": "A1:G5",
            "criteria": {"mode": "manual"},
        },
        {
            "action": "set_conditional_formatting",
            "sheet_id": "prices",
            "range": "F2:F5",
            "kind": "greater_than",
            "value": 100,
            "style": {"bg": {"rgb": "#dcfce7"}},
        },
        {
            "action": "set_data_validation",
            "sheet_id": "prices",
            "range": "B2:B5",
            "kind": "list",
            "values": ["BTC", "ETH"],
        },
    ]:
        state = service.apply(state, action_input).state_json

    sheet = state["sheets"]["prices"]
    assert sheet["columnData"]["0"]["w"] == 160
    assert sheet["freeze"] == {"xSplit": 1, "ySplit": 1, "startRow": 1, "startColumn": 1}
    assert sheet["mergeData"] == [{"startRow": 5, "endRow": 5, "startColumn": 0, "endColumn": 1}]
    lodge = state["custom"]["lodge"]
    assert lodge["filters"][0]["sheet_id"] == "prices"
    assert lodge["conditional_formats"][0]["sheet_id"] == "prices"
    assert lodge["data_validations"][0]["values"] == ["BTC", "ETH"]

    with pytest.raises(SpreadsheetActionError, match="overlaps"):
        service.apply(state, {"action": "merge_cells", "sheet_id": "prices", "range": "B6:C6"})


def test_row_column_mutation_and_sort_range() -> None:
    service = _service()
    state = service.apply(
        _stock_workbook(),
        {"action": "insert_rows", "sheet_id": "prices", "row": 2, "count": 1},
    ).state_json
    assert state["sheets"]["prices"]["cellData"]["3"]["1"]["v"] == "BTC"
    state = service.apply(
        state,
        {"action": "delete_rows", "sheet_id": "prices", "row": 2, "count": 1},
    ).state_json
    state = service.apply(
        state,
        {"action": "insert_columns", "sheet_id": "prices", "column": 2, "count": 1},
    ).state_json
    assert state["sheets"]["prices"]["cellData"]["0"]["3"]["v"] == "Open"
    state = service.apply(
        state,
        {"action": "delete_columns", "sheet_id": "prices", "column": 2, "count": 1},
    ).state_json
    state = service.apply(
        state,
        {
            "action": "sort_range",
            "sheet_id": "prices",
            "range": "A1:G5",
            "sort_column": 5,
            "descending": True,
        },
    ).state_json
    assert state["sheets"]["prices"]["cellData"]["1"]["5"]["v"] == 112


def test_pivot_sheet_chart_metadata_and_analysis_summary() -> None:
    service = _service()
    pivoted = service.apply(
        _stock_workbook(),
        {
            "action": "create_pivot_sheet",
            "source_sheet_id": "prices",
            "group_by": ["Ticker"],
            "values": [{"column": "Close", "agg": "avg"}],
            "sheet_name": "Ticker Summary",
        },
    )
    pivot_sheet_id = pivoted.result["pivot_sheet_id"]
    assert pivot_sheet_id in pivoted.state_json["sheets"]
    assert pivoted.state_json["sheets"][pivot_sheet_id]["cellData"]["1"]["0"]["v"] == "BTC"

    charted = service.apply(
        pivoted.state_json,
        {
            "action": "create_chart",
            "sheet_id": "prices",
            "data_range": "A1:G5",
            "anchor_range": "I2:N18",
            "title": "Close",
            "chart_type": "line",
            "x_field": "Date",
            "y_field": "Close",
        },
    )
    chart = charted.state_json["custom"]["lodge"]["charts"][0]
    assert chart["anchor_range"]["startColumn"] == 8
    assert chart["spec"]["data"]["values"][0]["Close"] == 108

    summary = service.query(charted.state_json, {"action": "read_analysis_summary"})
    assert summary["pivot_count"] == 1
    assert summary["chart_count"] == 1

    with pytest.raises(SpreadsheetActionError, match="external URLs"):
        service.apply(
            charted.state_json,
            {
                "action": "create_chart",
                "sheet_id": "prices",
                "data_range": "A1:G5",
                "anchor_range": "I2:N18",
                "spec": {
                    "$schema": "https://vega.github.io/schema/vega-lite/v5.json",
                    "data": {"url": "https://example.com/data.json"},
                    "mark": "line",
                },
            },
        )


def test_financial_technical_indicators_write_cached_formula_columns() -> None:
    result = _service().apply(
        _stock_workbook(),
        {
            "action": "add_technical_indicators",
            "sheet_id": "prices",
            "indicators": ["sma", "ema", "rsi", "macd", "bollinger", "vwap"],
        },
    )
    columns = result.result["indicator_columns"]
    assert {"SMA_7", "EMA_12", "RSI_14", "MACD", "MACD_signal", "VWAP"}.issubset(set(columns))
    sheet = result.state_json["sheets"]["prices"]
    first_indicator_column = 7
    first_indicator_cell = sheet["cellData"]["1"][str(first_indicator_column)]
    assert first_indicator_cell["f"].startswith("=")
    assert first_indicator_cell["v"] == 108
    assert result.state_json["custom"]["lodge"]["technical_indicators"][0]["sheet_id"] == "prices"
