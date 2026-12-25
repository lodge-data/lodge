"""Iceberg batches for :mod:`arrow_stream`.

The scan already carries the reader's row predicate and column projection, so
offsets and caps here count rows the reader may see.
"""

from __future__ import annotations

import time
from collections.abc import Iterator, Sequence
from typing import TYPE_CHECKING, Any

from backend.core.tables.duckdb.arrow_schema import _merge_declared_and_footer_schema
from backend.core.tables.duckdb.merge import _conform_to_schema

if TYPE_CHECKING:
    import pyarrow as pa


def iter_iceberg_batches(
    stream: Any,
    *,
    schema: "pa.Schema",
    row_cap: int | None,
    row_offset: int,
    max_batch_rows: int,
    columns: Sequence[str] | None,
) -> "Iterator[pa.Table]":
    import pyarrow as pa

    assert stream._batch_reader_factory is not None
    schema_started = time.perf_counter()
    reader = stream._batch_reader_factory(columns)
    stream._record_source("footer_schema_seconds", time.perf_counter() - schema_started)
    remaining_offset = row_offset
    remaining_rows = row_cap
    try:
        first_batch = True
        for record_batch in reader:
            table = pa.Table.from_batches([record_batch])
            if first_batch:
                schema = _merge_declared_and_footer_schema(schema, table.schema)
                if columns is None:
                    stream._set_schema(schema)
                first_batch = False
            stream._record_source("decode_batches", 1.0)
            stream._record_source("decode_rows", float(table.num_rows))
            stream._record_source("decode_bytes", float(table.nbytes))
            if remaining_offset >= table.num_rows:
                remaining_offset -= table.num_rows
                continue
            if remaining_offset:
                table = table.slice(remaining_offset)
                remaining_offset = 0
            if remaining_rows is not None:
                if remaining_rows <= 0:
                    break
                table = table.slice(0, min(remaining_rows, table.num_rows))
                remaining_rows -= table.num_rows
            for start in range(0, table.num_rows, max_batch_rows):
                yield _conform_to_schema(table.slice(start, max_batch_rows), schema)
    finally:
        close = getattr(reader, "close", None)
        if close is not None:
            close()
