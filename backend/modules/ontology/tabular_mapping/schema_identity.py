"""Mapping schema identity, separate from snapshot provenance annotations."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from backend.models.tables.data_tables import DataTable


def _json_hash(payload: Any) -> str:
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def schema_fingerprint(datatable: DataTable) -> str:
    # Column provenance changes the immutable snapshot, not what a mapping
    # reads. Re-pinning for this annotation alone would invalidate the exact
    # mapping snapshot held by an access-input approval.
    columns = []
    for original in datatable.columns or []:
        column = dict(original)
        column.pop("source_columns", None)
        columns.append(column)
    return _json_hash(
        {
            "datatable_id": str(datatable.id),
            "columns": columns,
            "pk_columns": datatable.pk_columns or [],
            "schema_overrides": datatable.schema_overrides or {},
        }
    )
