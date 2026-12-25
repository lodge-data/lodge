"""Sequential, snapshot-pinned inputs for SQL transform execution."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from itertools import chain
from typing import TYPE_CHECKING

from sqlmodel import Session

from backend.core.tables.duckdb.arrow_stream import open_datatable_arrow_stream
from backend.core.tables.duckdb.types import BlobUnavailableError
from backend.core.transforms.errors import TransformExecutionError
from backend.core.transforms.runners.stage_inputs import format_input_snapshot_unavailable_message

if TYPE_CHECKING:
    import pyarrow as pa

    from backend.models.tables.data_tables import DataTable


@contextmanager
def stream_sql_input(
    session: Session,
    table: DataTable,
    *,
    name: str,
    transaction_id: uuid.UUID | None,
    columns: list[str] | None = None,
) -> Iterator[pa.RecordBatchReader]:
    """Keep one source snapshot open until DuckDB has staged every batch."""
    import pyarrow as pa

    try:
        with open_datatable_arrow_stream(session, table, transaction_id=transaction_id) as stream:
            selected = None
            if columns is not None:
                requested = {column.casefold() for column in columns}
                selected = [name for name in stream.column_names if name.casefold() in requested]
                if len(selected) != len(columns):
                    raise TransformExecutionError(
                        f"SQL input {name!r} contains unknown or ambiguous column names"
                    )
            tables = stream.iter_batches(
                columns=selected, max_batch_rows=25_000, target_batch_bytes=4 * 1024 * 1024
            )
            try:
                first = next(tables, None)
                schema = first.schema if first is not None else stream.schema
                if first is None and selected is not None:
                    schema = pa.schema([schema.field(column) for column in selected])
                batches = (
                    batch
                    for arrow in chain(() if first is None else (first,), tables)
                    for batch in arrow.to_batches()
                )
                with pa.RecordBatchReader.from_batches(schema, batches) as reader:
                    yield reader
            finally:
                close = getattr(tables, "close", None)
                if close is not None:
                    close()
    except BlobUnavailableError as exc:
        raise TransformExecutionError(
            format_input_snapshot_unavailable_message(
                input_name=name,
                display_name=getattr(table, "display_name", None),
                datatable_id=table.id,
                detail="Parquet read failed; see server logs.",
            )
        ) from exc
