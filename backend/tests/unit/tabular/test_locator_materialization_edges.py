"""Locator additions used by materialization edge emitters."""

from __future__ import annotations

import uuid

import pytest

from backend.modules.asset_locators import validate_asset_locator
from backend.modules.assets import AssetKind

pytestmark = pytest.mark.unit


def test_network_workspace_pin_locator_accepts_entity_and_pin_uuids() -> None:
    entity_id = str(uuid.uuid4())
    pin_id = str(uuid.uuid4())
    assert validate_asset_locator(
        AssetKind.NETWORK_WORKSPACE,
        {"entity_id": entity_id, "pin_id": pin_id},
    ) == {"entity_id": entity_id, "pin_id": pin_id}


def test_workbook_sheet_locator_is_promoted_on_document_edges() -> None:
    assert validate_asset_locator(
        AssetKind.DOCUMENT,
        {"sheet_name": "Contacts", "sheet_index": 0, "table_index": 1},
    ) == {"sheet_name": "Contacts", "sheet_index": 0, "table_index": 1}


def test_datatable_extraction_locator_accepts_table_index() -> None:
    assert validate_asset_locator(
        AssetKind.DATATABLE,
        {"table_index": 2},
    ) == {"table_index": 2}
