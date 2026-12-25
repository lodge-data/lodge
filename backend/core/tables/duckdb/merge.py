"""Bounded-memory merge of DataTable parquet files.

Transform input staging and compaction both need "every live row of these
data files, in order, with position deletes applied, written to one parquet
file" without ever holding the table in memory. This module is that one
streaming copy: bytes are spilled to scratch undecoded, the schema is unified
from the parquet footers, and rows are copied through in batches sized by
decoded bytes, so peak memory is one batch plus writer buffers regardless of
how many rows the inputs hold.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Optional

from backend.models.tables.files import DataTableFile

if TYPE_CHECKING:
    import pathlib

    import pyarrow as pa

    from backend.core.tables.access.governor import ReadGovernor

# Bytes of decoded Arrow a single streamed read batch should target.
# 64 MiB is large enough that batching overhead is noise on narrow tables
# and small enough that a table of fetched web pages (~0.5 MB per row)
# stays well inside a transform runner's address-space limit.
_STREAM_TARGET_BATCH_BYTES = 64 * 1024 * 1024


@dataclass(frozen=True)
class StagedTableStats:
    """What a streamed DataTable write actually produced.

    ``uncompressed_bytes`` is the in-memory Arrow footprint a consumer will pay
    to read the file back — not the on-disk parquet size, which is ~6x smaller
    for text. Callers that size a memory limit for a subprocess need the former;
    using the compressed size under-provisions by the compression ratio.
    """

    rows: int
    uncompressed_bytes: int
    source_files: int


def parquet_uncompressed_bytes(metadata: Any) -> int:
    """Decoded Arrow footprint recorded in a parquet file's row-group metadata.

    Row groups carry ``total_byte_size`` uncompressed, so this costs a footer
    read rather than a decode. Callers sizing a memory limit need this number
    and not the on-disk size, which understates it by the compression ratio
    (~6x for the markdown a web-fetch connector produces)."""
    return sum(metadata.row_group(i).total_byte_size for i in range(metadata.num_row_groups))


def _filter_data_file(
    data_file: DataTableFile,
    arrow_table: "pa.Table",
    delete_positions: Mapping[uuid.UUID, Any],
    *,
    position_offset: int = 0,
    metric_callback: Callable[[str, float], None] | None = None,
) -> "pa.Table":
    """Drop rows from ``arrow_table`` whose positions appear in the
    delete set targeting ``data_file.id``.

    No deletes for this file → return the table unchanged. Some
    deletes → build a boolean mask (``True`` = keep) and use
    ``Table.filter`` which is the cheapest PyArrow way to take a
    subset by position.

    The cost is O(N) per file where N is the file's row count;
    for the typical case of "tens of files, each with thousands
    of rows" this is sub-millisecond. The compaction job is what
    keeps this bounded over time."""
    file_deletes = delete_positions.get(data_file.id)
    if file_deletes is None or len(file_deletes) == 0:
        return arrow_table
    # ``position_offset`` is where this table starts within its data file.
    # Whole-file callers pass 0; the streaming writer reads a file in several
    # batches and passes the running position, because delete vectors address
    # rows by position WITHIN the file, not within the batch.
    import numpy as np
    import pyarrow as pa

    positions = np.arange(
        position_offset,
        position_offset + arrow_table.num_rows,
        dtype=np.int64,
    )
    delete_array: Any = (
        file_deletes
        if isinstance(file_deletes, np.ndarray)
        else np.fromiter(file_deletes, dtype=np.int64)
    )
    mask_started = time.perf_counter()
    keep_mask = pa.array(~np.isin(positions, delete_array))
    if metric_callback is not None:
        metric_callback("delete_mask_seconds", time.perf_counter() - mask_started)
    filtered = arrow_table.filter(keep_mask)
    return filtered


def _conform_to_schema(table: "pa.Table", schema: "pa.Schema") -> "pa.Table":
    """Reshape ``table`` to exactly ``schema``, filling absent columns with
    nulls and casting mismatched types.

    Active files are written by independent commits, so they legitimately
    disagree: an upsert delta may omit ``__row_id``, and a batch whose column
    was all-null lands DOUBLE where a populated batch landed INT64. A single
    ``ParquetWriter`` fixes its schema at open time, so every batch has to be
    conformed to the unified schema before it is written.

    ``pa.concat_tables([schema.empty_table(), table], promote_options=
    "permissive")`` expresses the same rule in one line, but it copies the
    whole batch to do it. This function is on the streaming path whose entire
    purpose is bounding peak memory, so it reuses the existing column buffers
    and only materialises the columns that genuinely differ."""
    import pyarrow as pa

    if table.schema.equals(schema):
        return table

    column_names = set(table.column_names)
    arrays: list[Any] = []
    for field in schema:
        if field.name in column_names:
            column = table.column(field.name)
            if not column.type.equals(field.type):
                if column.null_count == len(column):
                    column = pa.chunked_array([pa.nulls(len(column), type=field.type)])
                else:
                    column = column.cast(field.type)
            arrays.append(column)
        else:
            arrays.append(pa.chunked_array([pa.nulls(table.num_rows, type=field.type)]))
    return pa.Table.from_arrays(arrays, schema=schema)


def _batch_rows_for(parquet_file: Any, target_bytes: int) -> int:
    """Rows per read batch that keeps one batch near ``target_bytes``.

    Batching by a fixed row count is wrong when row width varies by four orders
    of magnitude: 65,536 rows is trivial for a table of integers and ~32 GB for
    a table of fetched web pages. Derive the count from the file's own average
    row size instead, so peak memory is governed by bytes rather than by how
    many rows happen to be in the table."""
    metadata = parquet_file.metadata
    if metadata is None or metadata.num_rows <= 0:
        return 1024
    uncompressed = parquet_uncompressed_bytes(metadata)
    if uncompressed <= 0:
        return 1024
    avg_row_bytes = max(1, uncompressed // metadata.num_rows)
    return max(1, min(65_536, target_bytes // avg_row_bytes))


def merge_data_files_to_parquet(
    data_files: list[DataTableFile],
    delete_positions: Mapping[uuid.UUID, Any],
    dest: "pathlib.Path",
    *,
    scratch_dir: "pathlib.Path",
    row_cap: Optional[int] = None,
    target_batch_bytes: int = _STREAM_TARGET_BATCH_BYTES,
    governor: "ReadGovernor | None" = None,
) -> StagedTableStats:
    """Write the live rows of ``data_files`` (in order, deletes applied) to
    ``dest`` without ever holding them all in memory.

    With a ``governor`` only the rows and columns that reader may see are
    written, and files with nothing visible are never fetched. Without one the
    copy is complete, which is what compaction needs.

    Each file is fetched to ``scratch_dir`` as bytes (no decode), the unified
    schema is read from the parquet footers, and rows are then copied through
    in bounded batches. Peak memory is one batch plus writer buffers rather
    than the table. Scratch spills are removed before returning, including
    the partial file of a fetch that fails midway.

    ``row_cap`` stops after that many rows; files entirely past the cap are
    never fetched, the same per-file pushdown ``read_datatable_arrow`` applies.
    An empty ``data_files`` list writes a schema-less empty parquet."""
    import pyarrow as pa
    import pyarrow.parquet as pq

    from backend.core.tables.storage.parquet import fetch_parquet_blob_to_path

    if governor is not None:
        data_files = [f for f in data_files if not governor.skips(f)]
    if not data_files:
        pq.write_table(pa.table({}), dest)
        return StagedTableStats(rows=0, uncompressed_bytes=0, source_files=0)

    spilled: list[tuple[DataTableFile, pathlib.Path]] = []
    writer = None
    try:
        # Phase 1: bytes to disk, schema from the footer. No column data is
        # decoded here, so this costs one blob's transfer buffer, not one
        # decoded file.
        schemas = []
        planned_rows = 0
        for index, data_file in enumerate(data_files):
            if row_cap is not None and planned_rows >= row_cap:
                break
            spill_path = scratch_dir / f".merge_src_{data_file.id}_{index}.parquet"
            # Track BEFORE fetching so a fetch that dies partway is still
            # cleaned up below.
            spilled.append((data_file, spill_path))
            fetch_parquet_blob_to_path(data_file.parquet_object_key, spill_path)
            schemas.append(pq.read_schema(spill_path))
            if governor is None or governor.counts_are_exact(data_file):
                planned_rows += max(
                    0,
                    (data_file.row_count or 0) - len(delete_positions.get(data_file.id, ())),
                )
        # ``permissive`` because independent commits legitimately infer
        # different types for a column (all-null DOUBLE vs populated INT64).
        from backend.core.tables.duckdb.arrow_nulls import (
            parquet_column_is_all_null,
            unify_schemas_with_nulls,
        )

        if governor is not None:
            schemas = [
                pa.schema([schema.field(name) for name in governor.visible_columns(schema.names)])
                for schema in schemas
            ]

        def is_all_null(index: int, name: str) -> bool:
            parquet = pq.ParquetFile(spilled[index][1])
            try:
                deletes = delete_positions.get(spilled[index][0].id)
                if governor is not None or (deletes is not None and len(deletes) > 0):
                    from backend.core.tables.duckdb.arrow_null_stream import _visible_nulls

                    return _visible_nulls(
                        spilled[index][0], delete_positions, governor, parquet, [name]
                    )[name]
                return parquet_column_is_all_null(parquet, name)
            finally:
                parquet.close()

        unified = unify_schemas_with_nulls(schemas, is_all_null)

        # Phase 2: copy rows through in bounded batches.
        writer = pq.ParquetWriter(dest, unified)
        rows_written = 0
        uncompressed = 0
        for data_file, spill_path in spilled:
            if row_cap is not None and rows_written >= row_cap:
                break
            file_deletes = delete_positions.get(data_file.id)
            parquet_file = pq.ParquetFile(spill_path)
            try:
                batch_rows = _batch_rows_for(parquet_file, target_batch_bytes)
                # Position is per FILE, matching how delete vectors address rows.
                position = 0
                for batch in parquet_file.iter_batches(batch_size=batch_rows):
                    table = pa.Table.from_batches([batch])
                    batch_start = position
                    position += table.num_rows
                    if file_deletes is not None and len(file_deletes):
                        table = _filter_data_file(
                            data_file, table, delete_positions, position_offset=batch_start
                        )
                    if governor is not None:
                        table = governor.apply(table, keep_tuple_column=governor.unrestricted)
                    if row_cap is not None:
                        remaining = row_cap - rows_written
                        if remaining <= 0:
                            break
                        if table.num_rows > remaining:
                            table = table.slice(0, remaining)
                    if table.num_rows == 0:
                        continue
                    table = _conform_to_schema(table, unified)
                    writer.write_table(table)
                    rows_written += table.num_rows
                    uncompressed += table.nbytes
            finally:
                parquet_file.close()
    finally:
        if writer is not None:
            writer.close()
        for _data_file, spill_path in spilled:
            spill_path.unlink(missing_ok=True)

    return StagedTableStats(
        rows=rows_written,
        uncompressed_bytes=uncompressed,
        source_files=len(data_files),
    )


__all__ = [
    "StagedTableStats",
    "merge_data_files_to_parquet",
    "parquet_uncompressed_bytes",
]
