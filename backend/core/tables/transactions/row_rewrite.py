"""Publish a bounded row-governance rewrite without changing row data or order."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from sqlmodel import Session

from backend.core.tables.transactions.common import (
    _advance_branch_head,
    _assert_datatable_write_scope,
    _close_active_files,
    _ensure_stats_row,
    _publish_live_datatable_materialized,
    _refresh_stats_after_snapshot,
    _resolve_target_branch,
)
from backend.models.tables.data_tables import DataTable
from backend.models.tables.files import CONTENT_DATA, DataTableFile
from backend.models.tables.transactions import TRANSACTION_TYPE_SNAPSHOT, DataTableTransaction
from backend.workers.access_context import require_system_access


@dataclass(frozen=True)
class RewrittenFile:
    key: str
    rows: int
    size: int
    metadata: dict[str, Any]


def publish_native_rewrite(
    session: Session,
    table: DataTable,
    transaction_id: uuid.UUID,
    files: list[RewrittenFile],
    schema: list[dict],
    *,
    idempotency_key: str,
    archive_key: str | None = None,
) -> None:
    """Caller holds the source-head lock and live worker publication fence."""
    require_system_access()
    _assert_datatable_write_scope(table)
    rows = sum(file.rows for file in files)
    branch = _resolve_target_branch(session, dt=table, committed_by=None)
    transaction = DataTableTransaction(
        id=transaction_id,
        tenant_id=table.tenant_id,
        datatable_id=table.id,
        parent_transaction_id=branch.head_transaction_id,
        transaction_type=TRANSACTION_TYPE_SNAPSHOT,
        parquet_object_key=files[0].key,
        row_count=rows,
        effective_row_count=rows,
        committed_at=datetime.now(timezone.utc),
        schema_snapshot=schema,
        idempotency_key=idempotency_key,
        message="Row access rules updated",
    )
    session.add(transaction)
    session.flush()
    _close_active_files(session, datatable_id=table.id, end_transaction_id=transaction_id)
    row_id_start = 0
    for order, file in enumerate(files):
        session.add(
            DataTableFile(
                tenant_id=table.tenant_id,
                datatable_id=table.id,
                content=CONTENT_DATA,
                parquet_object_key=file.key,
                row_count=file.rows,
                size_bytes=file.size,
                begin_transaction_id=transaction_id,
                file_order=order,
                row_id_start=row_id_start,
                metadata_json=file.metadata,
            )
        )
        row_id_start += file.rows
    live_updated = _advance_branch_head(
        session,
        datatable=table,
        branch=branch,
        transaction_id=transaction_id,
        schema_snapshot=schema,
        row_count=rows,
    )
    _refresh_stats_after_snapshot(session, datatable_id=table.id, new_record_count=rows)
    stats = _ensure_stats_row(session, datatable_id=table.id, tenant_id=table.tenant_id)
    stats.active_file_count = len(files)
    session.add(stats)
    table.content_hash = None
    if archive_key is not None:
        table.archived_parquet_key = archive_key
    session.add(table)
    if live_updated:
        _publish_live_datatable_materialized(
            session,
            datatable=table,
            transaction=transaction,
            row_count=rows,
            columns_count=len(schema),
            materialization_context={"row_access_updated": True},
        )
