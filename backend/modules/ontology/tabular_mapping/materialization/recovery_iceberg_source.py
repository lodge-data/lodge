"""Bounded recovery reads of an Iceberg DataTable's pinned snapshot.

The Iceberg counterpart of the native recovery sources (``recovery_source`` and
``recovery_timeline_source``), with the same contract: one pinned, immutable
version is read once, every budget is checked against the planned scan before
any data file is opened, cancellation and the time budget are checked on every
batch, every planned row must be consumed, and the table must still be at the
same version, scope and schema afterwards.

A pinned Iceberg snapshot cannot change, so the planned scan is the manifest
the native sources re-read to prove their file catalog stayed put. Iceberg
data files carry their own record counts and sizes, so the budget needs no
object-storage size probe; delete files are refused, because a planned record
count would then no longer be the logical row count the proof compares.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator, Sequence
from copy import deepcopy
from typing import Any

import pyarrow as pa

from backend.core.tables.access.governor import ReadGovernor
from backend.core.tables.storage.tenant import datatable_storage_scope
from backend.models.tables.transactions import DataTableTransaction


def iter_iceberg_snapshot_batches(
    session: Any,
    *,
    table: Any,
    transaction_id: Any,
    columns: Sequence[str],
    check_cancel: Callable[[], None],
    audit: dict[str, Any],
    limits: Any,
    bound_error: str,
) -> Iterator[pa.RecordBatch]:
    """Yield the selected columns of ``table`` at ``transaction_id``, completely.

    ``audit`` receives ``files`` (path and planned rows of each data file),
    ``rows_total``, ``stored_bytes``, ``decoded_rows``, ``downloaded_bytes``
    (the planned file bytes: Iceberg reads whole files through its own FileIO)
    and ``seconds``; the caller marks it complete. ``bound_error`` is the
    caller's message for an exceeded budget, so both engines report alike.
    """
    from backend.core.tables.iceberg.reader import iceberg_scan

    started = time.monotonic()
    scope = (table.id, table.project_id, table.tenant_id, table.project_branch_id)
    declared_columns = deepcopy(table.columns)
    decoded = 0

    def check() -> None:
        check_cancel()
        if time.monotonic() - started > limits.seconds or decoded > limits.decoded_rows:
            raise ValueError(bound_error)

    def snapshot_id() -> int:
        check()
        session.refresh(table)
        transaction = session.get(DataTableTransaction, transaction_id)
        if (
            scope != (table.id, table.project_id, table.tenant_id, table.project_branch_id)
            or transaction_id is None
            or table.live_transaction_id != transaction_id
            or table.archived_at is not None
            or table.columns != declared_columns
            or transaction is None
            or transaction.datatable_id != table.id
            or type(transaction.iceberg_snapshot_id) is not int
        ):
            raise ValueError("Recovery snapshot source changed")
        return transaction.iceberg_snapshot_id

    pinned = snapshot_id()
    with datatable_storage_scope(table.tenant_id):
        scan = iceberg_scan(
            project_id=table.project_id,
            datatable_id=table.id,
            tenant_id=table.tenant_id,
            snapshot_id=pinned,
            governor=ReadGovernor.system(),
        )
        missing = set(columns) - set(scan.projection().column_names)
        if missing:
            raise ValueError("Recovery snapshot schema differs: missing columns")
        tasks = list(scan.plan_files())
        files = [task.file for task in tasks]
        if (
            not files
            or len(files) > limits.files
            or any(task.delete_files for task in tasks)
            or any(type(f.record_count) is not int or f.record_count < 0 for f in files)
            or any(type(f.file_size_in_bytes) is not int or f.file_size_in_bytes < 0 for f in files)
        ):
            raise ValueError("Recovery snapshot catalog is unsupported or exceeds its budget")
        planned_rows = sum(f.record_count for f in files)
        planned_bytes = sum(f.file_size_in_bytes for f in files)
        if planned_rows > limits.decoded_rows or planned_bytes > limits.downloaded_bytes:
            raise ValueError("Recovery snapshot catalog is unsupported or exceeds its budget")
        audit.update(rows_total=planned_rows, stored_bytes=planned_bytes)
        try:
            # The same pinned scan reads what it planned.
            reader = scan.select(*columns).to_arrow_batch_reader()
            for batch in reader:
                decoded += batch.num_rows
                check()
                yield batch
        finally:
            audit.update(
                decoded_rows=decoded,
                downloaded_bytes=planned_bytes,
                seconds=round(time.monotonic() - started, 3),
            )
    if decoded != planned_rows:
        raise ValueError("Recovery snapshot did not read every physical row")
    if snapshot_id() != pinned:
        raise ValueError("Recovery snapshot source changed")
    audit["files"] = [{"object_key": f.file_path, "rows": f.record_count} for f in files]


__all__ = ["iter_iceberg_snapshot_batches"]
