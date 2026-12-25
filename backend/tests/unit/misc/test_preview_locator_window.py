"""Focused previews must honor the requested rows or refuse the span."""

import sys

import pytest
from fastapi import HTTPException

from backend.api.tables.preview.helpers import _focused_window, _rows_for_locator


@pytest.mark.parametrize(
    ("locator", "window"),
    [
        ({"row_range": [600, 602]}, (600, 3)),
        ({"row_ids": [602, 600]}, (600, 3)),
        ({"row_range": [100, 599]}, (100, 500)),
        ({"row_key": "key"}, (0, 500)),
    ],
)
def test_focused_window_uses_the_requested_span(locator, window):
    assert _focused_window(20, locator) == window


@pytest.mark.parametrize(
    "locator",
    [
        {"row_range": [100, 600]},
        {"row_ids": [0, 500]},
        {"row_key": "key", "row_ids": [0, 500]},
        {"row_key": "key", "row_range": [0, 500]},
        {"row_ids": [0], "row_range": [0, 500]},
        {"row_ids": list(range(101))},
        {"row_ids": [True]},
        {"row_ids": [sys.maxsize]},
        {"row_ids": []},
        {"row_ids": None},
        {"row_range": None},
        {"row_range": [5, 4]},
        {"row_range": [0, "5"]},
    ],
)
def test_invalid_or_oversized_locator_is_refused(locator):
    with pytest.raises(HTTPException) as error:
        _focused_window(20, locator)
    assert error.value.status_code == 422


def test_row_selection_uses_absolute_indexes_and_never_substitutes_other_rows():
    rows = [{"n": 600}, {"n": 601}, {"n": 602}]
    assert _rows_for_locator(rows, {"row_ids": [602, 600]}, offset=600) == [rows[2], rows[0]]
    assert _rows_for_locator(rows, {"row_range": [600, 602]}, offset=600) == rows
    assert _rows_for_locator(rows, {"row_ids": [610]}, offset=600) == []
