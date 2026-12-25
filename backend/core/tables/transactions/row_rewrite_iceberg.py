"""Bounded file staging and atomic Iceberg publication for row-rule backfills."""

from __future__ import annotations

import shutil
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlmodel import Session

from backend.core.tables.iceberg import table_identifier
from backend.core.tables.iceberg.catalog_pointers import (
    CatalogPointer,
    catalog_pointer,
    track_catalog_move,
)
from backend.core.tables.iceberg.writer import LODGE_IDEMPOTENCY_PROP, ensure_table_for_overwrite
from backend.core.tables.transactions.common import (
    _advance_branch_head,
    _assert_datatable_write_scope,
    _ensure_stats_row,
    _publish_live_datatable_materialized,
    _resolve_target_branch,
)
from backend.core.tables.transactions.row_rewrite import RewrittenFile
from backend.models.tables.data_tables import DataTable
from backend.models.tables.transactions import TRANSACTION_TYPE_SNAPSHOT, DataTableTransaction
from backend.workers.access_context import require_system_access


class IcebergRowStage:
    def __init__(self, table: DataTable):
        from backend.core.tables.iceberg import get_catalog

        require_system_access()
        self.identifier = table_identifier(table.project_id, table.id, tenant_id=table.tenant_id)
        self.table = get_catalog().load_table(self.identifier)

    def put(self, path: Path) -> tuple[str, int]:
        location = self.table.location_provider().new_data_location(f"{uuid.uuid4()}.parquet")
        with path.open("rb") as source, self.table.io.new_output(location).create() as target:
            shutil.copyfileobj(source, target, length=1024 * 1024)
        return location, path.stat().st_size


def publish_iceberg_rewrite(
    session: Session,
    table: DataTable,
    transaction_id: uuid.UUID,
    files: list[RewrittenFile],
    schema: list[dict],
    arrow_schema: Any,
    *,
    archive_key: str | None = None,
) -> None:
    """Keep one catalog commit and the normal Postgres rollback compensation."""
    from pyiceberg.expressions import AlwaysTrue

    from backend.core.tables.iceberg import get_catalog

    require_system_access()
    _assert_datatable_write_scope(table)
    catalog = get_catalog()
    namespace, name = table_identifier(table.project_id, table.id, tenant_id=table.tenant_id)
    before = catalog_pointer(namespace, name)
    iceberg = ensure_table_for_overwrite(catalog, (namespace, name), arrow_schema)
    key = f"access-rule:{transaction_id}"
    with iceberg.transaction() as change:
        change.delete(AlwaysTrue())
        change.add_files(
            [file.key for file in files], snapshot_properties={LODGE_IDEMPOTENCY_PROP: key}
        )
    after = CatalogPointer(namespace, name, iceberg.metadata_location, before.location)
    track_catalog_move(session, before, after)
    snapshot = iceberg.current_snapshot()
    if snapshot is None:
        raise RuntimeError("The row-rule rewrite did not create an Iceberg snapshot")
    rows = sum(file.rows for file in files)
    branch = _resolve_target_branch(session, dt=table, committed_by=None)
    transaction = DataTableTransaction(
        id=transaction_id,
        tenant_id=table.tenant_id,
        datatable_id=table.id,
        parent_transaction_id=branch.head_transaction_id,
        transaction_type=TRANSACTION_TYPE_SNAPSHOT,
        parquet_object_key=f"iceberg://{namespace}/{name}",
        row_count=rows,
        effective_row_count=rows,
        iceberg_snapshot_id=snapshot.snapshot_id,
        committed_at=datetime.now(timezone.utc),
        schema_snapshot=schema,
        idempotency_key=key,
        message="Row access rules updated",
    )
    session.add(transaction)
    session.flush()
    live_updated = _advance_branch_head(
        session,
        datatable=table,
        branch=branch,
        transaction_id=transaction_id,
        schema_snapshot=schema,
        row_count=rows,
    )
    stats = _ensure_stats_row(session, datatable_id=table.id, tenant_id=table.tenant_id)
    stats.record_count, stats.active_file_count = rows, 0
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
