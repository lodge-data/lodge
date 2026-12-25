"""Pure value builders used by the tabular row hot loop."""

from __future__ import annotations

import json
from typing import Any

from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.ontology.tabular_mapping.common import _json_safe_scalar
from backend.modules.ontology.tabular_mapping.materialization.property_checks import (
    MappedPropertyCheck,
)
from backend.modules.ontology.tabular_mapping.materialization.row_errors import RowDataError


def mapped_property_value(
    raw: Any, mapping: dict[str, Any], check: MappedPropertyCheck | None = None
) -> Any:
    """One mapped cell as stored: ``check`` (the column's type check) when it has one.

    Raises :class:`RowDataError`, failing the row, for a cell the property's
    declared type cannot hold.
    """

    if raw is None or raw == "":
        return None
    safe = _json_safe_scalar(raw)
    if mapping.get("type") == "json" and isinstance(safe, str):
        try:
            safe = _json_safe_scalar(json.loads(safe))
        except json.JSONDecodeError as exc:
            name = mapping.get("property", "unknown")
            raise RowDataError(f"JSON property {name!r} contains invalid JSON") from exc
    return safe if check is None else check.apply(safe)


def tabular_source_base(
    mapping: TabularOntologyMapping,
    datatable: DataTable,
) -> dict[str, Any]:
    return {
        "mapping_id": str(mapping.id),
        "datatable_id": str(datatable.id),
        "source_transaction_id": (
            str(datatable.live_transaction_id) if datatable.live_transaction_id else None
        ),
    }


__all__ = ["mapped_property_value", "tabular_source_base"]
