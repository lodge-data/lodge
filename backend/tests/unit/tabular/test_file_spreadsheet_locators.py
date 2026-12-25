"""Original spreadsheet files retain their exact extraction location in lineage."""

import pytest

from backend.modules.asset_locators import (
    LocatorValidationError,
    format_locator_breadcrumb,
    validate_asset_locator,
)
from backend.modules.assets import AssetKind

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    "locator,label",
    [
        ({"table_index": 0}, "File > table 0"),
        (
            {"sheet_name": "Participants", "sheet_index": 0, "table_index": 1},
            "File > sheet Participants > table 1",
        ),
        ({"sheet_index": 2, "table_index": 0}, "File > sheet 2 > table 0"),
    ],
)
def test_file_spreadsheet_location_is_validated_and_visible(locator, label):
    assert validate_asset_locator(AssetKind.FILE, locator) == locator
    assert format_locator_breadcrumb(AssetKind.FILE, locator) == label


@pytest.mark.parametrize(
    "locator",
    [
        {"table_index": -1},
        {"sheet_index": -1},
        {"table_index": True},
        {"sheet_index": "0"},
        {"sheet_name": "x" * 257},
        {"sheet_name": 123},
        {"table_index": 0, "unknown": "value"},
    ],
)
def test_file_spreadsheet_location_rejects_invalid_fields(locator):
    with pytest.raises(LocatorValidationError):
        validate_asset_locator(AssetKind.FILE, locator)
