"""Select complete mapping identity groups from authenticated physical rows."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from backend.core.tables.ingestion.column_schema import is_internal_column

if TYPE_CHECKING:
    from backend.modules.ontology.tabular_mapping.common import MappingValidation


@dataclass(frozen=True)
class TableRowGroups:
    """Reader-owned mapping selection, with no client rows or value callbacks."""

    table_id: uuid.UUID
    validation: MappingValidation
    row_keys: frozenset[str]

    @property
    def required_columns(self) -> frozenset[str]:
        return frozenset(
            name
            for name in (*self.validation.identity_columns, *self.validation.row_filter)
            if not is_internal_column(name)
        )

    def key(self, row: Mapping[str, Any]) -> str | None:
        from backend.modules.ontology.tabular_mapping.materialization.keys import _safe_row_key

        values = dict(row)
        if not self.validation.row_matches(values):
            return None
        key = _safe_row_key(datatable_id=self.table_id, validation=self.validation, row=values)
        return key if key in self.row_keys else None
