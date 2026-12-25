"""Typed builders for high-volume DataTable locator emission."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from backend.modules.asset_locators.validation import _validate_datatable_locator
from backend.modules.asset_locators.validation_common import (
    _assert_json_payload,
    _assert_json_payload_size,
)


@dataclass(frozen=True, slots=True)
class _ValidatedDatatableRowLocator:
    """A validated row locator reusable across several relationship cells."""

    _base: dict[str, Any]

    def for_columns(self, columns: list[str], *, role: str = "source_locator") -> dict[str, Any]:
        normalized_columns = _validate_datatable_locator({"columns": columns}, role).get(
            "columns", []
        )
        locator = dict(self._base)
        if len(normalized_columns) == 1:
            locator["cell"] = {
                "row_key": locator["row_key"],
                "column": normalized_columns[0],
            }
        elif normalized_columns:
            locator["columns"] = normalized_columns
        # Every component has already passed the same strict grammar. Recheck
        # only the combined encoded-size bound instead of recursively
        # normalizing the identical row identity for every relationship.
        _assert_json_payload_size(locator, role)
        return locator


def validated_datatable_row_locator(
    *,
    row_key: str,
    identity: Mapping[str, Any],
    transaction_id: Any | None = None,
    role: str = "source_locator",
) -> _ValidatedDatatableRowLocator:
    """Validate the common row portion once for high-fanout cell locators."""

    raw: dict[str, Any] = {"row_key": row_key, "identity": identity}
    if transaction_id is not None:
        raw["transaction_id"] = transaction_id
    normalized = _validate_datatable_locator(raw, role)
    _assert_json_payload(normalized, role)
    return _ValidatedDatatableRowLocator(normalized)


def datatable_cell_locator(
    *,
    row_key: str,
    identity: Mapping[str, Any],
    columns: list[str],
    transaction_id: Any | None = None,
    role: str = "source_locator",
) -> dict[str, Any]:
    """Build a validated cell locator without generic asset-kind dispatch.

    The generic entry point validates the complete untrusted object before
    dispatch and again after normalization. This typed builder validates each
    DataTable component directly and runs the bounded payload check once.
    """

    raw: dict[str, Any] = {
        "row_key": row_key,
        "identity": identity,
    }
    if len(columns) == 1:
        raw["cell"] = {"row_key": row_key, "column": columns[0]}
    elif columns:
        raw["columns"] = columns
    if transaction_id is not None:
        raw["transaction_id"] = transaction_id
    normalized = _validate_datatable_locator(raw, role)
    _assert_json_payload(normalized, role)
    return normalized


__all__ = [
    "datatable_cell_locator",
    "validated_datatable_row_locator",
]
