"""Datatable snapshot recorder.

Captures a point-in-time snapshot of a :class:`DataTable` into the
generic :class:`AssetVersion` store. Snapshot payload:

::

    {
      "display_name": "Q1 Responses",
      "pg_table_name": "data_xxxx_q1_responses",
      "columns": [{"name": "id", "type": "integer"}, ...],
      "row_count": 12345,
      "source_filename": "responses.csv",
      "status": "active",
      "archived_at": "2026-01-01T00:00:00+00:00" | null,
      "expected_schema": [...] | null,
      "sample_rows": [{"id": 1, ...}, ...],
      "sample_limit": 1000,
      "sample_truncated": false
    }

The ``sample_rows`` list caps at ``sample_limit`` rows. Putting
millions of rows into a JSONB blob would blow memory and the
row-size limit, so full row dumps are out of scope here; the
sample is enough for diff UIs + audit trail. Restore from sample
+ schema works for tables under the cap, and large-table restore
runs through the object-storage backend.

Callers: the ingest hook fires ``snapshot_datatable`` after every
successful ``create_data_table`` so every table carries a ``v1``
at birth + a new version on every re-ingest. The manual endpoint
lets operators pin a specific label ("pre-review",
"2026-Q1-final") when they want a named checkpoint.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any, Optional

from sqlmodel import Session

from backend.core.security.sql_safety import is_valid_data_table_name
from backend.models.assets.versions import AssetVersion
from backend.models.tables.data_tables import DataTable
from backend.modules.assets import AssetKind
from backend.modules.versions.core.service import AssetVersionError, create_version
from backend.modules.versions.snapshots.locking import locked_snapshot_source

logger = logging.getLogger(__name__)

# Cap on sample_rows per snapshot. 1,000 rows × ~N columns of
# plain types fits comfortably inside Postgres's JSONB row-size
# budget (default TOAST threshold 2 KB per row of JSONB text
# lives on disk; a ~100 KB blob compresses fine) and is more
# than enough for a reviewer skimming the snapshot on an info
# page. Larger tables are truncated; ``sample_truncated`` flags
# the caller.
DEFAULT_SAMPLE_LIMIT = 1_000

# Absolute upper bound the endpoint layer accepts even if a caller
# passes a huge value. Keeps one slow caller from dragging down
# the snapshot path.
MAX_SAMPLE_LIMIT = 10_000


class DatatableSnapshotError(AssetVersionError):
    """Raised when a datatable snapshot can't be built (table
    missing, unsafe pg_table_name, read failure). Separate type
    from the generic :class:`AssetVersionError` so the ingest
    hook can swallow snapshot errors without also swallowing
    unrelated version-service failures."""


def build_datatable_snapshot(
    session: Session,
    datatable: DataTable,
    *,
    sample_limit: int = DEFAULT_SAMPLE_LIMIT,
) -> dict[str, Any]:
    """Read the datatable's current state + sample rows into a
    JSON-serializable dict. Pure function apart from the session
    read — does not mutate the datatable row or the sample table.

    Does NOT call :func:`create_version`. Split so callers that
    only need the payload (debug dumps, drift detection) can
    access it without a storage commit.
    """
    sample_limit = max(1, min(int(sample_limit), MAX_SAMPLE_LIMIT))
    if not is_valid_data_table_name(datatable.pg_table_name):
        # Defense in depth: pg_table_name is allowlist-validated
        # at creation, but a hand-edited row could slip an unsafe
        # identifier past. Don't embed the value in the snapshot
        # if we can't safely read from it.
        raise DatatableSnapshotError(
            f"Refusing to snapshot datatable with unsafe pg_table_name: {datatable.pg_table_name!r}"
        )

    sample_rows: list[dict[str, Any]] = []
    # With Parquet-backed storage there's no per-asset Postgres
    # projection for new DataTables; the sample-rows fetch goes
    # through tiered_read which serves from the latest transaction's
    # parquet via DuckDB and falls through to the legacy live
    # Postgres tier only for older Postgres-projected DataTables.
    # Without this swap every new
    # DataTable's v1 snapshot would silently land with empty
    # samples (the previous SELECT * path would 42P01 against the
    # missing projection and the broad except below would swallow
    # it).
    try:
        from backend.core.tables.storage.tiered_read import TieredReadError, read_rows

        result = read_rows(session, datatable, limit=sample_limit)
        for row in result.rows:
            sample_rows.append(_coerce_row(row))
    except TieredReadError as exc:
        # The data is genuinely gone (no live, no archive). Capture
        # whatever metadata we have and log so the operator can
        # reconcile. Don't raise — losing sample data on a corrupt
        # table is better than losing the metadata snapshot
        # altogether.
        logger.warning(
            "Sample-row read failed (TieredReadError) for datatable %s (%s): %s",
            datatable.id,
            datatable.pg_table_name,
            exc,
        )
    except Exception as exc:  # noqa: BLE001
        # Defense-in-depth for an unexpected error from the read
        # path (e.g. transient DuckDB / object-storage failure).
        # Same posture as before — log + empty samples rather
        # than blocking the snapshot.
        logger.warning(
            "Sample-row read failed for datatable %s (%s): %s",
            datatable.id,
            datatable.pg_table_name,
            exc,
        )

    # LIMIT N guarantees at most N rows, so a full batch signals
    # possible truncation. ``==`` rather than ``>=`` avoids
    # depending on the external ``row_count`` metadata, which
    # could drift from reality (pg table written but DataTable.
    # row_count not updated).
    sample_truncated = len(sample_rows) == sample_limit

    return {
        "datatable_id": str(datatable.id),
        "project_id": str(datatable.project_id),
        "display_name": datatable.display_name,
        "pg_table_name": datatable.pg_table_name,
        "columns": list(datatable.columns or []),
        "row_count": int(datatable.row_count or 0),
        "source_filename": datatable.source_filename,
        "status": datatable.status,
        "archived_at": datatable.archived_at.isoformat() if datatable.archived_at else None,
        "expected_schema": list(datatable.expected_schema)
        if datatable.expected_schema is not None
        else None,
        "sample_limit": sample_limit,
        "sample_truncated": sample_truncated,
        "sample_rows": sample_rows,
    }


def _coerce_row(row: dict[str, Any]) -> dict[str, Any]:
    """Convert non-JSON-serializable values to strings.

    Postgres returns ``datetime``, ``Decimal``, ``UUID``, bytes,
    etc. that psycopg2 hands back as Python objects. The version
    service's fail-fast ``json.dumps`` check rejects any of these,
    so we coerce here — stringification preserves the value
    visually in the snapshot + keeps the blob JSON-clean. Lossy
    for Decimal precision, but the sample is for display + diff,
    not for numeric computation on the snapshot itself.
    """
    import datetime as _dt
    import decimal
    import uuid as _uuid

    coerced: dict[str, Any] = {}
    for k, v in row.items():
        if v is None or isinstance(v, (bool, int, float, str)):
            coerced[k] = v
        elif isinstance(v, (_dt.datetime, _dt.date, _dt.time)):
            coerced[k] = v.isoformat()
        elif isinstance(v, decimal.Decimal):
            coerced[k] = str(v)
        elif isinstance(v, _uuid.UUID):
            coerced[k] = str(v)
        elif isinstance(v, (bytes, bytearray, memoryview)):
            # Binary columns — preserve length for diff but don't
            # serialize the raw content (could be huge + non-text).
            coerced[k] = f"<bytes:{len(bytes(v))}>"
        elif isinstance(v, (list, dict)):
            # JSONB columns — already JSON-compatible.
            coerced[k] = v
        else:
            # Defensive catch-all: unknown types stringified so
            # json.dumps doesn't explode.
            coerced[k] = str(v)
    return coerced


def snapshot_datatable(
    session: Session,
    datatable_id: uuid.UUID,
    *,
    label: Optional[str] = None,
    actor_id: Optional[uuid.UUID] = None,
    sample_limit: int = DEFAULT_SAMPLE_LIMIT,
) -> AssetVersion:
    """Build and persist a snapshot of the datatable.

    Raises :class:`DatatableSnapshotError` on missing datatable
    or unsafe pg_table_name. Caller owns the outer transaction;
    this function flushes but does not commit.
    """
    datatable = locked_snapshot_source(session, DataTable, datatable_id, AssetKind.DATATABLE)
    if datatable is None:
        raise DatatableSnapshotError(f"DataTable {datatable_id} not found")
    snapshot = build_datatable_snapshot(session, datatable, sample_limit=sample_limit)
    return create_version(
        session,
        AssetKind.DATATABLE,
        datatable_id,
        snapshot,
        label=label,
        actor_id=actor_id,
    )


__all__ = [
    "DEFAULT_SAMPLE_LIMIT",
    "MAX_SAMPLE_LIMIT",
    "DatatableSnapshotError",
    "build_datatable_snapshot",
    "snapshot_datatable",
]
