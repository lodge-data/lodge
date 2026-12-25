"""Shared sub-asset locator contract.

Locators are bounded JSON dictionaries that point at a position inside
an asset: document paragraphs/spans/chunks, DataTable rows/columns/cells,
ontology properties, spreadsheet cells, and
workspace-level fallbacks. The surrounding ``AssetKind`` is the
discriminator, so the wire shape stays compatible with the citation
locators Lodge already stores on ``asset_edges.locator`` and
``edge_metadata["target_locator"]``.
"""

from __future__ import annotations

from backend.modules.asset_locators.datatable_builders import (
    datatable_cell_locator,
    validated_datatable_row_locator,
)
from backend.modules.asset_locators.format import format_locator_breadcrumb
from backend.modules.asset_locators.references import validate_locator_references
from backend.modules.asset_locators.validation import (
    MAX_LOCATOR_BYTES,
    MAX_LOCATOR_ID_LENGTH,
    MAX_LOCATOR_ITEMS,
    MAX_LOCATOR_STRING_LENGTH,
    LocatorValidationError,
    datatable_row_locator,
    explicit_locator_kinds,
    validate_asset_locator,
)

__all__ = [
    "MAX_LOCATOR_BYTES",
    "MAX_LOCATOR_ID_LENGTH",
    "MAX_LOCATOR_ITEMS",
    "MAX_LOCATOR_STRING_LENGTH",
    "LocatorValidationError",
    "datatable_cell_locator",
    "datatable_row_locator",
    "explicit_locator_kinds",
    "format_locator_breadcrumb",
    "validate_asset_locator",
    "validated_datatable_row_locator",
    "validate_locator_references",
]
