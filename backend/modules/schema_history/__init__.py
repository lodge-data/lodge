"""Datatable schema history.

Append-only snapshot stream. The datatable save path calls
:func:`record_schema_snapshot_if_changed` on every mutation; the
history viewer reads :func:`snapshots_for_datatable`; drift
detection compares the latest snapshot to an expected
schema.
"""

from backend.modules.schema_history.diff import SchemaDiff, diff_schemas
from backend.modules.schema_history.drift import (
    emit_drift_event_if_drifted,
    schema_drift,
)
from backend.modules.schema_history.service import (
    columns_equal,
    latest_snapshot,
    record_schema_snapshot,
    record_schema_snapshot_if_changed,
    snapshots_for_datatable,
)

__all__ = [
    "SchemaDiff",
    "columns_equal",
    "diff_schemas",
    "emit_drift_event_if_drifted",
    "latest_snapshot",
    "record_schema_snapshot",
    "record_schema_snapshot_if_changed",
    "schema_drift",
    "snapshots_for_datatable",
]
