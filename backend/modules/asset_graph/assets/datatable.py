"""``datatable`` and ``schema_snapshot`` — per-DataTable metadata
@assets.

Two assets sharing a new ``datatables`` partition dimension:

- ``datatable`` (per-DataTable, partitioned). Refreshes the row's
  ``columns`` + ``row_count`` from the live ``pg_table_name`` table
  via ``information_schema`` introspection. Returns the live schema
  so downstream assets can consume it without redundant
  introspection.
- ``schema_snapshot`` (per-DataTable, partitioned, deps={"datatable"}).
  Calls ``record_schema_snapshot_if_changed`` and
  ``emit_drift_event_if_drifted`` on the now-fresh DataTable row.

Why two assets, not one:

Splitting lets the DAG express "I want the freshest metadata"
(materialize ``datatable``) separately from "I want a full audit
trail" (materialize ``schema_snapshot``, which transitively
materializes ``datatable``). The same separation that
``document.chunks`` / ``document.vectors`` enforces for documents.

Partition dimension:

This is the first non-document partition. The new
``DATATABLES_PARTITION_SPEC`` aliases the dimension name
``datatables`` so a sensor that registers a new DataTable UUID
makes that key visible to both assets.

Compute contract:

- ``context.partition_key`` MUST be a DataTable UUID for both
  assets.
- ``datatable`` writes back ``columns`` + ``row_count`` on the
  shared session (the runner owns the outer commit). Returns
  ``{datatable_id, columns_count, row_count, columns}``.
- ``schema_snapshot`` reads the now-fresh DataTable row,
  delegates to ``record_schema_snapshot_if_changed`` (no-op if
  schema hasn't changed) and ``emit_drift_event_if_drifted``,
  then returns ``{datatable_id, snapshot_id, drifted}``.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any

from sqlalchemy import text

from backend.core.security.sql_safety import is_valid_data_table_name, quote_ident
from backend.models.tables.data_tables import DataTable
from backend.modules.asset_graph import DynamicPartitionsSpec, asset
from backend.modules.asset_graph.runtime.runner import RunContext
from backend.modules.assets.types import AssetKind
from backend.modules.events import build_domain_event, publish_and_persist
from backend.modules.lineage.materialization_contract import build_materialization_event_payload
from backend.modules.schema_history import (
    emit_drift_event_if_drifted,
    record_schema_snapshot_if_changed,
)

logger = logging.getLogger(__name__)


class DataTableAssetError(Exception):
    """Raised when the datatable / schema_snapshot compute fns
    can't proceed — missing partition key, datatable not found,
    pg_table_name fails the strict allowlist. Distinct exception
    class so per-asset handlers can decide retry vs skip."""


#: Shared partition dimension for per-datatable assets. The
#: network_mapping asset reuses the same name if a similar
#: per-datatable pattern fits.
DATATABLES_PARTITION_SPEC = DynamicPartitionsSpec(name="datatables")


_PG_TABLE_NAME_PREVIEW_LEN = 32


def _safe_pg_table_name_preview(value: Any) -> str:
    """Render an attacker-controlled ``pg_table_name`` for inclusion
    in error messages. The runner caps ``AssetRunResult.error`` at
    500 chars and that field surfaces in admin UI / audit log /
    exported run summaries — channels with broader read access
    than the offending DataTable row. Truncate + strip non-printable
    chars + cap at 32 chars so a row whose ``pg_table_name`` was
    set via raw SQL touch can't smuggle a payload (newlines,
    delimiters, control chars) through the error pipeline."""
    text = str(value) if value is not None else "<None>"
    cleaned = "".join(c if c.isprintable() and c not in ("\r", "\n") else "?" for c in text)
    if len(cleaned) > _PG_TABLE_NAME_PREVIEW_LEN:
        cleaned = cleaned[:_PG_TABLE_NAME_PREVIEW_LEN] + "..."
    return cleaned


def _resolve_datatable(session: Any, partition_key: str | None) -> DataTable:
    """Validate the partition key + load the DataTable row.

    Centralized so both assets share identical error messages —
    operators see the same failure shape regardless of which asset
    surfaced the bad partition key.
    """
    if not partition_key:
        raise DataTableAssetError(
            "asset requires a partition_key (DataTable UUID); got None. "
            "Invoke via per-partition dispatch."
        )
    try:
        datatable_id = uuid.UUID(partition_key)
    except (ValueError, AttributeError) as exc:
        raise DataTableAssetError(
            f"asset partition_key {partition_key!r} is not a valid UUID."
        ) from exc

    table = session.get(DataTable, datatable_id)
    if table is None:
        raise DataTableAssetError(
            f"DataTable {datatable_id} not found — partition key references "
            "a deleted or never-existing row."
        )
    if not is_valid_data_table_name(table.pg_table_name):
        # The naming regex is enforced at create-time; a row that
        # fails it now is either schema drift, a manual SQL touch,
        # or a reserved-table-name attack. Fail loudly rather than
        # interpolate into a SQL string. The regex is strict
        # (``^data_[a-z0-9]{8}_[a-z0-9_]{1,40}$``) so dots / quotes
        # / spaces / Unicode all fail; if it's ever loosened to
        # accept schema-qualified names, ``_live_row_count``'s
        # ``quote_ident`` interpolation becomes the operative
        # defense and needs auditing.
        raise DataTableAssetError(
            f"DataTable {datatable_id} pg_table_name "
            f"{_safe_pg_table_name_preview(table.pg_table_name)!r} "
            "fails the project-scoped naming allowlist; refusing to introspect."
        )
    return table


def _introspect_live_schema(session: Any, pg_table_name: str) -> list[dict]:
    """Read ``information_schema.columns`` for ``pg_table_name`` in
    the current schema. Returns ``[{"name", "type"}, ...]`` in
    ordinal order.

    Two distinct safety properties:

    1. *No SQL injection here.* ``pg_table_name`` is bound as a
       ``$``-parameter to the ``WHERE table_name = :name`` clause;
       ``information_schema.columns`` is a regular catalog view,
       not a dynamic identifier. Adversarial input only causes
       the lookup to return zero rows.
    2. *The allowlist check in `_resolve_datatable` is required
       for ``_live_row_count`` (next function), where the
       identifier MUST be interpolated.* That helper relies on
       the upstream check; the validation is not redundant.

    ``current_schema()`` filter scopes results to the search-path
    primary schema (today: a single shared ``public`` schema for
    every project). If a future deployment adopts per-tenant
    schemas, this query + ``_live_row_count`` both need the
    project's schema name passed explicitly.
    """
    rows = session.execute(
        text(
            "SELECT column_name, data_type "
            "FROM information_schema.columns "
            "WHERE table_schema = current_schema() AND table_name = :name "
            "ORDER BY ordinal_position"
        ),
        {"name": pg_table_name},
    ).all()
    return [{"name": r[0], "type": r[1]} for r in rows]


def _live_row_count(session: Any, pg_table_name: str) -> int:
    """``SELECT COUNT(*)`` against the live data table.

    ``pg_table_name`` is interpolated into the SQL because Postgres
    cannot bind identifiers as parameters. The ``is_valid_data_table_name``
    allowlist in ``_resolve_datatable`` is the operative defense
    against injection; ``quote_ident`` here is defense-in-depth.
    See ``_introspect_live_schema`` for the schema-scoping note —
    same single-schema assumption applies.
    """
    quoted = quote_ident(pg_table_name)
    result = session.execute(text(f"SELECT COUNT(*) FROM {quoted}"))  # nosec B608
    row = result.one()
    return int(row[0])


# ---------------------------------------------------------------------
# datatable @asset
# ---------------------------------------------------------------------

_DATATABLE_REGISTRATION_KWARGS: dict[str, Any] = {
    "key": "datatable",
    "description": (
        "Per-DataTable freshness. Re-introspects columns + row_count "
        "from the live pg_table_name and writes them back to the "
        "DataTable row."
    ),
    "group": "ingestion",
    "partitions": DATATABLES_PARTITION_SPEC,
}


def materialize_datatable(*, context: RunContext) -> dict:
    """Refresh one DataTable's metadata from its live backing
    data. Writes ``columns`` + ``row_count`` back to the row in
    the runner's outer transaction.

    When a live transaction exists, read columns +
    row_count directly off the transaction row — no SQL against
    the per-asset Postgres projection needed. The legacy
    information_schema introspection + COUNT(*) fallback only
    fires for DataTables created before the transaction model
    landed, and is retired once the transaction model fully
    supersedes them.

    Idempotent on stable backing data: re-running with no row
    changes produces the same column list + row_count.
    """
    from backend.models.tables.transactions import DataTableTransaction

    session = context.session
    table = _resolve_datatable(session, context.partition_key)

    if table.live_transaction_id is not None:
        tx = session.get(DataTableTransaction, table.live_transaction_id)
        if tx is None or tx.datatable_id != table.id:
            # Pointer is set but transaction missing — genuine
            # inconsistency. Fall through to the legacy path so
            # operator triage works (the Postgres projection may
            # still have rows even when the transaction row is
            # missing).
            columns = _introspect_live_schema(session, table.pg_table_name)
            row_count = _live_row_count(session, table.pg_table_name)
        elif tx.schema_snapshot:
            columns = list(tx.schema_snapshot)
            row_count = int(tx.row_count or 0)
        else:
            # Empty/None schema_snapshot on a real transaction is
            # unexpected (commit_snapshot writes columns_meta
            # unconditionally). Don't silently overwrite the
            # row's existing columns with [] — fall back to live
            # introspection so a transient anomaly doesn't wipe
            # the columns metadata. logger.warning so operators
            # see the case.
            logger.warning(
                "datatable %s live transaction %s has empty schema_snapshot; "
                "falling back to live introspection rather than overwriting "
                "DataTable.columns with []",
                table.id,
                tx.id,
            )
            columns = _introspect_live_schema(session, table.pg_table_name)
            row_count = int(tx.row_count or 0)
    else:
        columns = _introspect_live_schema(session, table.pg_table_name)
        row_count = _live_row_count(session, table.pg_table_name)

    table.columns = columns
    table.row_count = row_count
    session.add(table)
    publish_and_persist(
        session,
        build_domain_event(
            actor_id=None,
            verb="datatable.materialized",
            asset_kind="datatable",
            asset_id=table.id,
            project_id=table.project_id,
            tenant_id=table.tenant_id,
            payload=build_materialization_event_payload(
                base={
                    "columns_count": len(columns),
                    "row_count": row_count,
                    "source": "asset_graph",
                },
                producer_kind="asset_graph",
                producer_id="datatable",
                materialization_role="datatable_metadata_refresh",
                target_asset_kind=AssetKind.DATATABLE,
                target_asset_id=table.id,
                target_mode="commit_existing",
            ),
        ),
    )

    logger.info(
        "datatable refreshed: datatable_id=%s columns=%d row_count=%d",
        table.id,
        len(columns),
        row_count,
    )
    return {
        "datatable_id": str(table.id),
        "columns_count": len(columns),
        "row_count": row_count,
        "columns": columns,
    }


def register_datatable_asset() -> None:
    """Apply the @asset decorator with canonical kwargs. Called at
    module import; tests re-call after ``_clear_registry()``."""
    asset(**_DATATABLE_REGISTRATION_KWARGS)(materialize_datatable)


# ---------------------------------------------------------------------
# schema_snapshot @asset
# ---------------------------------------------------------------------

_SCHEMA_SNAPSHOT_REGISTRATION_KWARGS: dict[str, Any] = {
    "key": "schema_snapshot",
    "description": (
        "Per-DataTable schema-history snapshot + drift evaluation. "
        "Records a new datatable_schema_snapshots row only when the "
        "schema has changed since the last snapshot; emits "
        "datatable.schema.drift DomainEvents when the live schema "
        "diverges from expected_schema."
    ),
    "group": "ingestion",
    "deps": frozenset({"datatable"}),
    "partitions": DATATABLES_PARTITION_SPEC,
}


def materialize_schema_snapshot(*, context: RunContext) -> dict:
    """Capture a point-in-time schema snapshot for one DataTable +
    evaluate drift against ``expected_schema``.

    Reads the DataTable row from the runner's session — by the time
    this asset runs, the upstream ``datatable`` asset has already
    refreshed ``columns`` (in the same uncommitted session, so
    visible without a flush boundary).
    """
    session = context.session
    table = _resolve_datatable(session, context.partition_key)

    snapshot = record_schema_snapshot_if_changed(
        session,
        datatable_id=table.id,
        columns=table.columns or [],
        tenant_id=table.tenant_id,
    )

    diff = emit_drift_event_if_drifted(
        session,
        table=table,
        observed_schema=table.columns or [],
    )

    drifted = diff is not None and not diff.is_empty
    logger.info(
        "schema_snapshot recorded: datatable_id=%s wrote_snapshot=%s drifted=%s",
        table.id,
        snapshot is not None,
        drifted,
    )
    return {
        "datatable_id": str(table.id),
        "snapshot_id": str(snapshot.id) if snapshot else None,
        "drifted": drifted,
    }


def register_schema_snapshot_asset() -> None:
    """Apply the @asset decorator with canonical kwargs. Called at
    module import; tests re-call after ``_clear_registry()``."""
    asset(**_SCHEMA_SNAPSHOT_REGISTRATION_KWARGS)(materialize_schema_snapshot)


# Production-time registration. Tests that wipe the registry call
# both register helpers from their fixture.
register_datatable_asset()
register_schema_snapshot_asset()


__all__ = [
    "DATATABLES_PARTITION_SPEC",
    "DataTableAssetError",
    "materialize_datatable",
    "materialize_schema_snapshot",
    "register_datatable_asset",
    "register_schema_snapshot_asset",
]
