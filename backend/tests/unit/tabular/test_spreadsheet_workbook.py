from __future__ import annotations

import pytest

from backend.core.spreadsheets.workbook import (
    DEFAULT_WORKSHEET_COLUMN_COUNT,
    DEFAULT_WORKSHEET_ROW_COUNT,
    SpreadsheetWorkbookBoundsError,
    normalize_workbook_bounds,
)


def test_normalize_workbook_bounds_lifts_legacy_small_sheet() -> None:
    state = normalize_workbook_bounds(
        {
            "sheetOrder": ["s1"],
            "sheets": {
                "s1": {
                    "rowCount": 20,
                    "columnCount": 7,
                    "cellData": {"0": {"6": {"v": "G"}}},
                },
            },
        }
    )

    sheet = state["sheets"]["s1"]
    assert sheet["rowCount"] == DEFAULT_WORKSHEET_ROW_COUNT
    assert sheet["columnCount"] == DEFAULT_WORKSHEET_COLUMN_COUNT
    assert sheet["cellData"]["0"]["6"]["v"] == "G"


def test_normalize_workbook_bounds_caps_legacy_oversized_sheet() -> None:
    state = normalize_workbook_bounds(
        {
            "sheetOrder": ["s1"],
            "sheets": {
                "s1": {
                    "rowCount": DEFAULT_WORKSHEET_ROW_COUNT + 1,
                    "columnCount": DEFAULT_WORKSHEET_COLUMN_COUNT + 1,
                    "cellData": {
                        "0": {"0": {"v": "kept"}},
                        str(DEFAULT_WORKSHEET_ROW_COUNT): {"0": {"v": "too low"}},
                        "1": {
                            str(DEFAULT_WORKSHEET_COLUMN_COUNT): {"v": "too wide"},
                        },
                    },
                },
            },
        }
    )

    sheet = state["sheets"]["s1"]
    assert sheet["rowCount"] == DEFAULT_WORKSHEET_ROW_COUNT
    assert sheet["columnCount"] == DEFAULT_WORKSHEET_COLUMN_COUNT
    assert sheet["cellData"] == {"0": {"0": {"v": "kept"}}}


@pytest.mark.parametrize(
    "sheet",
    [
        {"rowCount": DEFAULT_WORKSHEET_ROW_COUNT + 1},
        {"columnCount": DEFAULT_WORKSHEET_COLUMN_COUNT + 1},
        {"cellData": {str(DEFAULT_WORKSHEET_ROW_COUNT): {"0": {"v": "too low"}}}},
        {"cellData": {"0": {str(DEFAULT_WORKSHEET_COLUMN_COUNT): {"v": "too wide"}}}},
    ],
)
def test_normalize_workbook_bounds_enforced_limits_reject_overflow(
    sheet: dict,
) -> None:
    with pytest.raises(SpreadsheetWorkbookBoundsError):
        normalize_workbook_bounds(
            {"sheets": {"s1": sheet}},
            enforce_excel_limits=True,
        )
