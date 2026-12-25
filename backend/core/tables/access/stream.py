"""Row masking for native Parquet streams.

A native stream reads physical files, so offsets and caps are applied to rows
the reader may see only after each batch is masked. The tuple column is read
whenever any file carries it, so no batch reaches a viewer unmasked.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from typing import TYPE_CHECKING, Any

from backend.core.tables.access.scope import ACCESS_TUPLE_COLUMN

if TYPE_CHECKING:
    import pyarrow as pa


def stream_masks_rows(stream: Any) -> bool:
    """Whether batches from ``stream`` must be masked for its reader."""
    return (
        not stream.governor.unrestricted
        and stream.batch_reader_is_native
        and ACCESS_TUPLE_COLUMN in stream.physical_names
        and stream.counts_need_scan
    )


def mask_and_window(
    batches: "Iterator[pa.Table]",
    governor: Any,
    *,
    row_cap: int | None,
    row_offset: int,
) -> "Iterator[pa.Table]":
    """Mask each physical batch, then apply the offset and cap to what remains."""
    remaining_offset = row_offset
    remaining_rows = row_cap
    for table in batches:
        if remaining_rows is not None and remaining_rows <= 0:
            return
        table = governor.apply(table)
        if remaining_offset:
            if table.num_rows <= remaining_offset:
                remaining_offset -= table.num_rows
                continue
            table = table.slice(remaining_offset)
            remaining_offset = 0
        if remaining_rows is not None and table.num_rows > remaining_rows:
            table = table.slice(0, remaining_rows)
        if table.num_rows == 0:
            continue
        if remaining_rows is not None:
            remaining_rows -= table.num_rows
        yield table


def iter_masked_batches(
    stream: Any,
    *,
    row_cap: int | None,
    row_offset: int,
    target_batch_bytes: int,
    max_batch_rows: int,
    columns: Sequence[str] | None,
) -> "Iterator[pa.Table]":
    """Native stream batches the reader may see, windowed by visible rows."""
    governor = stream.governor
    wanted = governor.visible_columns(list(columns) if columns is not None else stream.schema.names)
    from backend.core.tables.duckdb.merge import _conform_to_schema

    for table in mask_and_window(
        stream.iter_physical_batches(
            row_cap=None,
            row_offset=0,
            target_batch_bytes=target_batch_bytes,
            max_batch_rows=max_batch_rows,
            columns=[*wanted, ACCESS_TUPLE_COLUMN],
            conform=False,
        ),
        governor,
        row_cap=row_cap,
        row_offset=row_offset,
    ):
        yield _conform_to_schema(table, stream._projected_schema(wanted))


def visible_row_count(stream: Any, stored_count: int) -> int:
    """Rows the reader may see; the stored count when every file is wholly visible."""
    if not stream_masks_rows(stream) and not stream.counts_need_scan:
        return stored_count
    names = stream.schema.names
    first = names[:1]
    if not first:
        return 0
    return sum(
        table.num_rows
        for table in stream.iter_batches(
            columns=first, max_batch_rows=65_536, target_batch_bytes=16 * 1024 * 1024
        )
    )
