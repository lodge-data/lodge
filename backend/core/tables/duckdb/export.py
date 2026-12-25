"""Whole-table exports of a DataTable's merged active rows."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, Optional

from sqlmodel import Session

from backend.core.tables.access.governor import ReadGovernor
from backend.core.tables.duckdb.merge import (
    _STREAM_TARGET_BATCH_BYTES,
    StagedTableStats,
    merge_data_files_to_parquet,
)
from backend.core.tables.duckdb.storage import (
    _load_delete_positions,
    _resolve_active_files,
    read_datatable_arrow,
)
from backend.core.tables.storage.tenant import datatable_storage_scope
from backend.models.tables.data_tables import STORAGE_FORMAT_ICEBERG, DataTable

if TYPE_CHECKING:
    import pathlib

    import pyarrow as pa


def write_datatable_parquet(
    session: Session,
    datatable: DataTable,
    dest: "pathlib.Path",
    *,
    transaction_id: Optional[uuid.UUID] = None,
    row_cap: Optional[int] = None,
    scratch_dir: Optional["pathlib.Path"] = None,
    target_batch_bytes: int = _STREAM_TARGET_BATCH_BYTES,
) -> StagedTableStats:
    """Write merged rows under the tenant recorded on the DataTable."""

    with datatable_storage_scope(datatable.tenant_id):
        return _write_datatable_parquet(
            session,
            datatable,
            dest,
            transaction_id=transaction_id,
            row_cap=row_cap,
            scratch_dir=scratch_dir,
            target_batch_bytes=target_batch_bytes,
        )


def _write_datatable_parquet(
    session: Session,
    datatable: DataTable,
    dest: "pathlib.Path",
    *,
    transaction_id: Optional[uuid.UUID] = None,
    row_cap: Optional[int] = None,
    scratch_dir: Optional["pathlib.Path"] = None,
    target_batch_bytes: int = _STREAM_TARGET_BATCH_BYTES,
) -> StagedTableStats:
    """Write a DataTable's merged active rows to ``dest`` without ever holding
    the whole table in memory.

    ``read_datatable_arrow`` decodes every active file into a list and then
    concatenates, so its peak is roughly twice the table's uncompressed size —
    both the per-file tables and the merged copy are live at once. That is
    wasteful for any caller whose next move is to write the result straight
    back out to a parquet file, which is exactly what transform input staging
    does. This resolves the active file set and streams it through
    :func:`merge_data_files_to_parquet` instead.

    Iceberg tables keep the materialised path — PyIceberg owns its own scan and
    there is no per-file set to stream here."""
    import pyarrow.parquet as pq

    if datatable.storage_format == STORAGE_FORMAT_ICEBERG:
        table = read_datatable_arrow(
            session, datatable, transaction_id=transaction_id, row_cap=row_cap
        )
        pq.write_table(table, dest)
        return StagedTableStats(
            rows=table.num_rows, uncompressed_bytes=table.nbytes, source_files=1
        )

    files = _resolve_active_files(session, datatable, transaction_id)
    data_files = [f for f in files if f.content == "data"]
    delete_files = [f for f in files if f.content == "delete"]
    delete_positions = _load_delete_positions(delete_files) if delete_files else {}
    return merge_data_files_to_parquet(
        data_files,
        delete_positions,
        dest,
        scratch_dir=scratch_dir if scratch_dir is not None else dest.parent,
        row_cap=row_cap,
        target_batch_bytes=target_batch_bytes,
        governor=ReadGovernor.for_snapshot(session, datatable, transaction_id),
    )


def arrow_table_to_ipc_bytes(table: "pa.Table") -> bytes:
    """Serialize an Arrow Table as IPC stream bytes ready for HTTP
    transport. Sibling helper for HTTP endpoints that hand Arrow
    output to a browser-side consumer (for example, a chart renderer,
    duckdb-wasm)."""
    import pyarrow as pa
    import pyarrow.ipc as ipc

    sink = pa.BufferOutputStream()
    with ipc.new_stream(sink, table.schema) as writer:
        writer.write_table(table)
    return sink.getvalue().to_pybytes()


__all__ = ["arrow_table_to_ipc_bytes", "write_datatable_parquet"]
