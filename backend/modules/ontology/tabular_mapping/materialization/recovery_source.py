"""Bounded immutable snapshot reads for complete retained graph verification."""

import tempfile
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import pyarrow.parquet as pq

from backend.core.tables.duckdb.merge import _batch_rows_for
from backend.core.tables.duckdb.storage import _resolve_active_files
from backend.core.tables.storage.parquet import _get_backend
from backend.core.tables.storage.tenant import datatable_storage_scope
from backend.core.tables.transactions.change_rows import ChangeRows, _CapacityFile
from backend.models.tables.data_tables import STORAGE_FORMAT_ICEBERG
from backend.modules.ontology.tabular_mapping.materialization.recovery_iceberg_source import (
    iter_iceberg_snapshot_batches,
)


@dataclass(frozen=True)
class RecoveryReadLimit:
    files: int = 32
    decoded_rows: int = 4_000_000
    downloaded_bytes: int = 768 * 1024 * 1024
    seconds: int = 120


def iter_bounded_source_batches(
    session,
    *,
    table,
    transaction_id,
    columns,
    check_cancel,
    audit,
    limits,
    local_file=None,
    max_local_bytes=0,
):
    """Read a pinned immutable snapshot once for complete graph comparison.

    This avoids downloading the same files for each relationship page. Only the
    explicitly selected columns are decoded, and no source/index is written.
    Exhaustion proves complete source consumption, not correctness of outputs.
    The consumer must close this iterator if it stops or raises between batches.
    """
    audit.clear()
    audit.update(complete=False, files=[], decoded_rows=0, downloaded_bytes=0)
    if (
        not callable(check_cancel)
        or not columns
        or len(set(columns)) != len(columns)
        or len(columns) > 16
        or any(not isinstance(column, str) or not column for column in columns)
        or any(
            type(getattr(limits, key)) is not int or getattr(limits, key) <= 0
            for key in ("files", "decoded_rows", "downloaded_bytes", "seconds")
        )
    ):
        raise ValueError("Snapshot recovery requires explicit bounded reads and cancellation")
    if local_file is not None and (
        not isinstance(local_file, Path)
        or type(max_local_bytes) is not int
        or not 0 < max_local_bytes <= 64 * 1024 * 1024
    ):
        raise ValueError("Local source read requires explicit reserved scratch capacity")
    if table.storage_format == STORAGE_FORMAT_ICEBERG:
        yield from iter_iceberg_snapshot_batches(
            session,
            table=table,
            transaction_id=transaction_id,
            columns=columns,
            check_cancel=check_cancel,
            audit=audit,
            limits=limits,
            bound_error="Recovery snapshot reached its resource bound",
        )
        audit["complete"] = True
        return
    scope = table.id, table.project_id, table.tenant_id, table.project_branch_id
    started = time.monotonic()
    reader = None

    def check():
        check_cancel()
        if time.monotonic() - started > limits.seconds or (
            reader is not None
            and (
                reader.downloaded_bytes > limits.downloaded_bytes
                or reader.decoded_data_rows > limits.decoded_rows
            )
        ):
            raise ValueError("Recovery snapshot reached its resource bound")

    def current_files():
        check()
        session.refresh(table)
        if (
            scope != (table.id, table.project_id, table.tenant_id, table.project_branch_id)
            or table.archived_at is not None
            or transaction_id is None
            or table.live_transaction_id != transaction_id
        ):
            raise ValueError("Recovery snapshot source changed")
        files = _resolve_active_files(session, table, transaction_id)
        for file in files:
            session.refresh(file)
        if (
            not files
            or len(files) > limits.files
            or any(
                file.content != "data"
                or type(file.row_count) is not int
                or file.row_count < 0
                or type(file.size_bytes) is not int
                or file.size_bytes < 0
                for file in files
            )
            or sum(file.row_count for file in files) > limits.decoded_rows
            or sum(file.size_bytes for file in files) > limits.downloaded_bytes
        ):
            raise ValueError("Recovery snapshot catalog is unsupported or exceeds its budget")
        return files

    def manifest(files):
        return [
            (str(file.id), file.parquet_object_key, file.row_count, file.size_bytes)
            for file in files
        ]

    files = current_files()
    expected = manifest(files)
    audit["rows_total"] = sum(file.row_count for file in files)
    # Native transaction catalogs may record zero until storage statistics are
    # populated. Read object metadata instead of treating zero as free storage.
    with datatable_storage_scope(table.tenant_id):
        backend = _get_backend()
        stored_bytes = 0
        object_sizes = {}
        for file in files:
            check()
            size = backend.stored_size(file.parquet_object_key)
            if type(size) is not int or size <= 0:
                raise ValueError("Recovery source object has no bounded physical size")
            object_sizes[file.parquet_object_key] = size
            stored_bytes += size
            if stored_bytes > limits.downloaded_bytes:
                raise ValueError("Recovery source objects exceed the read budget")
        audit["stored_bytes"] = stored_bytes
    with tempfile.TemporaryDirectory(prefix="lodge-recovery-snapshot-") as temporary:
        reader = ChangeRows(Path(temporary), columns, 4096, check, 8 * 1024 * 1024)
        try:
            with datatable_storage_scope(table.tenant_id):
                for file in files:
                    check()
                    count = 0
                    with _snapshot_parquet(
                        reader,
                        file.parquet_object_key,
                        object_sizes[file.parquet_object_key],
                        local_file,
                        max_local_bytes,
                        check,
                    ) as parquet:
                        if parquet.metadata.num_rows != file.row_count or any(
                            column not in parquet.schema_arrow.names for column in columns
                        ):
                            raise ValueError(
                                "Recovery snapshot schema or physical row count differs"
                            )
                        for batch in parquet.iter_batches(
                            batch_size=min(4096, _batch_rows_for(parquet, 8 * 1024 * 1024)),
                            columns=columns,
                        ):
                            reader.decoded_data_rows += batch.num_rows
                            count += batch.num_rows
                            check()
                            yield batch
                    check()
                    if count != file.row_count:
                        raise ValueError("Recovery snapshot did not read every physical row")
                    audit["files"].append(
                        dict(file_id=str(file.id), object_key=file.parquet_object_key, rows=count)
                    )
            if manifest(current_files()) != expected:
                raise ValueError("Recovery snapshot file catalog changed")
        finally:
            audit.update(
                decoded_rows=reader.decoded_data_rows,
                downloaded_bytes=reader.downloaded_bytes,
                seconds=round(time.monotonic() - started, 3),
            )
            reader.close()
        audit["complete"] = True


@contextmanager
def _snapshot_parquet(reader, key, stored_bytes, local_file, max_local_bytes, check):
    # Small files use one authenticated download inside the caller's existing
    # graph reservation. Larger objects retain the bounded range-reader path.
    if local_file is None or stored_bytes > max_local_bytes:
        with reader._delete_parquet(key) as parquet:
            yield parquet
        return
    # Charge the full physical object before requesting it. Partial/cancelled
    # transfers conservatively consume this budget too.
    reader.downloaded_bytes += stored_bytes
    check()

    def capacity(incoming):
        check()
        used = local_file.stat().st_size if local_file.exists() else 0
        if used + incoming > max_local_bytes:
            raise ValueError("Recovery source file exceeds reserved local capacity")

    try:
        with _CapacityFile(local_file, capacity) as destination:
            _get_backend().download_to(key, destination)
        check()
        with pq.ParquetFile(local_file) as parquet:
            yield parquet
    finally:
        local_file.unlink(missing_ok=True)
