"""Iceberg-backed commit path for DataTable transactions.

When a DataTable's ``storage_format == "iceberg"``, the three public commit
functions (``commit_snapshot``/``commit_append``/``commit_upsert``) delegate
here. This reuses the branch/stats/ledger/event machinery in
:mod:`backend.core.tables.transactions.common` so the ``/transactions`` API,
branch/checkout reads, and the ``datatable.materialized`` event stay identical
to the native path — only the row data lives in Iceberg instead of a hand-rolled
Parquet snapshot + ``DataTableFile`` set.

Consistency model: the Iceberg commit lands FIRST, then the Postgres ledger row
is written. If the ledger's transaction rolls back, the catalog pointer is put
back where it was (``catalog_pointers``), so the next append or upsert builds on
the rows Lodge recorded and never on the discarded snapshot, whose files remain
as unreferenced history. A retry with the same key commits afresh. We
deliberately do NOT attempt a distributed two-phase commit.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Optional

import pandas as pd
from sqlmodel import Session

from backend.core.tables.iceberg.catalog_pointers import (
    CatalogPointer,
    catalog_pointer,
    track_catalog_move,
)
from backend.core.tables.ingestion.core import INTERNAL_ROW_ID_COLUMN
from backend.core.tables.storage.parquet import ParquetIOError, write_parquet_blob
from backend.core.tables.storage.tenant import datatable_storage_scope
from backend.core.tables.transactions.common import (
    _advance_branch_head,
    _assert_datatable_write_scope,
    _build_transaction_key,
    _ensure_stats_row,
    _publish_live_datatable_materialized,
    _resolve_target_branch,
)
from backend.core.tables.transactions.types import CommittedTransaction, TransactionCommitError
from backend.models.tables.data_tables import DataTable
from backend.models.tables.transactions import (
    TRANSACTION_TYPE_APPEND,
    TRANSACTION_TYPE_SNAPSHOT,
    TRANSACTION_TYPE_UPSERT,
    DataTableTransaction,
)

if TYPE_CHECKING:
    from backend.models.tables.branches import DataTableBranch

logger = logging.getLogger(__name__)


def iceberg_upsert_schema(
    dt: DataTable,
    df: pd.DataFrame,
    schema_snapshot: list[dict],
) -> tuple[pd.DataFrame, list[dict]]:
    """Align Iceberg upserts to the existing table schema.

    Iceberg merge requires the source frame to cast to the table schema. Lodge
    tables created through ingestion include internal columns such as
    ``__row_id`` even when connector sources do not. Generate fresh row ids for
    incoming rows and use the persisted DataTable schema so reruns can upsert
    into an existing table instead of failing on the hidden column.

    Columns the incoming rows add are appended to the persisted schema, never
    dropped: the writer evolves the Iceberg table additively, as the native
    engine does.
    """

    columns = dt.columns if isinstance(dt.columns, list) else []
    column_names = [str(column.get("name")) for column in columns if isinstance(column, dict)]
    if INTERNAL_ROW_ID_COLUMN in column_names and INTERNAL_ROW_ID_COLUMN not in df.columns:
        df = df.copy()
        df[INTERNAL_ROW_ID_COLUMN] = [str(uuid.uuid4()) for _ in range(len(df))]
    if not columns:
        return df, schema_snapshot
    known = set(column_names)
    added = [
        column
        for column in schema_snapshot
        if isinstance(column, dict) and str(column.get("name")) not in known
    ]
    return df, [*columns, *added]


def commit_iceberg(
    session: Session,
    *,
    dt: DataTable,
    df: pd.DataFrame,
    transaction_type: str,
    schema_snapshot: list[dict],
    idempotency_key: str,
    key_columns: Optional[list[str]] = None,
    committed_by: Optional[uuid.UUID] = None,
    message: Optional[str] = None,
    downstream_policy: str | None = None,
    materialization_context: dict[str, Any] | None = None,
    content_fingerprint: str | None = None,
    target_branch: "DataTableBranch | None" = None,
) -> CommittedTransaction:
    """Write ``df`` to the DataTable's Iceberg table and record a ledger row.

    Caller (the native ``commit_*`` wrapper) has already loaded ``dt`` and run
    the idempotency-key dedup against the Postgres ledger.
    """
    _assert_datatable_write_scope(dt)
    from backend.core.tables.iceberg import dataframe_to_arrow, get_catalog, table_identifier
    from backend.core.tables.iceberg.writer import (
        SnapshotInfo,
        ensure_table_for_overwrite,
        ensure_table_for_write,
        iceberg_append,
        iceberg_overwrite,
        iceberg_upsert,
    )

    catalog = get_catalog()
    namespace, table_name = table_identifier(dt.project_id, dt.id, tenant_id=dt.tenant_id)
    # The namespace is created on the table-create path inside the writer, not
    # here, so we don't pay a catalog round-trip on every commit.
    arrow_table = dataframe_to_arrow(df, schema_snapshot)
    identifier = (namespace, table_name)
    # Captured before ensure_table: a schema evolution is a catalog commit too.
    before = catalog_pointer(namespace, table_name)

    # Keep the ledger row uncommitted while admitting the producing model and
    # retaining its requirements, before the catalog can publish new bytes.
    transaction_id = uuid.uuid4()
    if target_branch is None:
        target_branch = _resolve_target_branch(session, dt=dt, committed_by=committed_by)
    tx = DataTableTransaction(
        id=transaction_id,
        tenant_id=dt.tenant_id,
        datatable_id=dt.id,
        parent_transaction_id=target_branch.head_transaction_id,
        transaction_type=transaction_type,
        parquet_object_key=f"iceberg://{namespace}/{table_name}",
        row_count=len(df),
        committed_at=datetime.now(timezone.utc),
        committed_by=committed_by,
        schema_snapshot=schema_snapshot,
        idempotency_key=idempotency_key,
        message=message,
        content_fingerprint=content_fingerprint,
    )
    session.add(tx)
    session.flush()
    from backend.modules.modeling.output_access import protect_model_table_snapshot

    protect_model_table_snapshot(session, dt, tx, materialization_context)

    info: SnapshotInfo
    if transaction_type == TRANSACTION_TYPE_SNAPSHOT:
        table = ensure_table_for_overwrite(catalog, identifier, arrow_table.schema)
        info = iceberg_overwrite(table, arrow_table, idempotency_key=idempotency_key)
    elif transaction_type == TRANSACTION_TYPE_APPEND:
        table = ensure_table_for_write(catalog, identifier, arrow_table.schema)
        info = iceberg_append(table, arrow_table, idempotency_key=idempotency_key)
    elif transaction_type == TRANSACTION_TYPE_UPSERT:
        # ``key_columns`` is resolved + validated by the caller (commit_upsert
        # resolves key_columns or dt.pk_columns and checks they're in the frame).
        if not key_columns:
            raise TransactionCommitError(
                f"iceberg upsert requires resolved key_columns; DataTable {dt.id} got none."
            )
        table = ensure_table_for_write(catalog, identifier, arrow_table.schema)
        info = iceberg_upsert(
            table, arrow_table, join_cols=list(key_columns), idempotency_key=idempotency_key
        )
    else:  # pragma: no cover - guarded by the typed callers
        raise TransactionCommitError(f"unknown transaction_type {transaction_type!r}")
    # The write leaves ``table`` at the metadata file the catalog now names.
    after = CatalogPointer(namespace, table_name, table.metadata_location, before.location)
    track_catalog_move(session, before, after)

    delta_object_key: str | None = None
    if transaction_type == TRANSACTION_TYPE_APPEND:
        delta_object_key = _build_transaction_key(dt.project_id, dt.id, transaction_id)
        try:
            with datatable_storage_scope(dt.tenant_id):
                write_parquet_blob(df, delta_object_key)
        except ParquetIOError as exc:
            raise TransactionCommitError(str(exc)) from exc
    tx.effective_row_count = info.total_records
    tx.iceberg_snapshot_id = info.snapshot_id
    tx.delta_object_key = delta_object_key
    session.add(tx)
    session.flush()

    # Iceberg manifests own physical file tracking, so we don't maintain
    # DataTableFile rows; the stats row still carries record_count to keep the
    # row-count surfaces (and any compaction heuristics) consistent.
    stats = _ensure_stats_row(session, datatable_id=dt.id, tenant_id=dt.tenant_id)
    stats.record_count = info.total_records
    stats.active_file_count = 0
    session.add(stats)

    live_updated = _advance_branch_head(
        session,
        datatable=dt,
        branch=target_branch,
        transaction_id=tx.id,
        schema_snapshot=schema_snapshot,
        row_count=info.total_records,
    )
    if live_updated:
        _publish_live_datatable_materialized(
            session,
            datatable=dt,
            transaction=tx,
            row_count=info.total_records,
            columns_count=len(schema_snapshot),
            downstream_policy=downstream_policy,
            materialization_context=materialization_context,
        )

    logger.info(
        "iceberg %s committed: datatable=%s tx=%s parent=%s branch=%s snapshot=%s rows=%d total=%d",
        transaction_type,
        dt.id,
        tx.id,
        tx.parent_transaction_id,
        target_branch.name,
        info.snapshot_id,
        len(df),
        info.total_records,
    )
    return CommittedTransaction(
        transaction_id=tx.id,
        parquet_object_key=tx.parquet_object_key,
        row_count=len(df),
    )


__all__ = ["commit_iceberg"]
