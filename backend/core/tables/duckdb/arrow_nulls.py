"""Unify independently written Arrow schemas without giving nulls a type."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import pyarrow as pa
    import pyarrow.parquet as pq


def unify_schemas_with_nulls(
    schemas: Sequence["pa.Schema"], is_all_null: Callable[[int, str], bool]
) -> "pa.Schema":
    """Ignore a conflicting physical type only when that file has no values.

    Ordinary compatible schemas keep Arrow's normal promotion rules. A real
    disagreement between present values remains an error; no value is cast to
    text or dropped to make an incompatible append appear successful.
    """
    import pyarrow as pa

    try:
        return pa.unify_schemas(schemas, promote_options="permissive")
    except pa.ArrowTypeError as exc:
        original = exc

    names = {field.name for schema in schemas for field in schema}
    conflicts: set[str] = set()
    for name in names:
        fields = [schema.field(name) for schema in schemas if name in schema.names]
        try:
            pa.unify_schemas([pa.schema([field]) for field in fields], promote_options="permissive")
        except pa.ArrowTypeError:
            conflicts.add(name)

    null_fields: set[tuple[int, str]] = set()
    for name in conflicts:
        indices = [i for i, schema in enumerate(schemas) if name in schema.names]
        null_indices = [i for i in indices if is_all_null(i, name)]
        # If no file has a value, retain one physical type instead of making
        # the output null-typed, which cannot accept later values or casts.
        if len(null_indices) == len(indices):
            null_indices = null_indices[1:]
        null_fields.update((i, name) for i in null_indices)
    if not null_fields:
        raise original

    normalized = [
        pa.schema(
            [
                field.with_type(pa.null()) if (i, field.name) in null_fields else field
                for field in schema
            ],
            metadata=schema.metadata,
        )
        for i, schema in enumerate(schemas)
    ]
    return pa.unify_schemas(normalized, promote_options="permissive")


def parquet_column_is_all_null(
    parquet: "pq.ParquetFile", name: str, *, column_index: int | None = None
) -> bool:
    """Prove nullness from footer statistics or a bounded scan of one column."""
    from backend.core.tables.duckdb.merge import _STREAM_TARGET_BATCH_BYTES, _batch_rows_for

    metadata = parquet.metadata
    if metadata is not None:
        proven = True
        for i in range(metadata.num_row_groups):
            group = metadata.row_group(i)
            if column_index is not None and column_index < group.num_columns:
                column = group.column(column_index)
                matches = [column] if column.path_in_schema == name else []
            else:
                matches = [
                    group.column(j)
                    for j in range(group.num_columns)
                    if group.column(j).path_in_schema == name
                ]
            if len(matches) != 1:
                proven = False
                break
            stats = matches[0].statistics
            if stats is None or not stats.has_null_count:
                proven = False
                break
            if stats.null_count != group.num_rows:
                return False
        if proven:
            return True
    for batch in parquet.iter_batches(
        columns=[name], batch_size=_batch_rows_for(parquet, _STREAM_TARGET_BATCH_BYTES)
    ):
        if len(batch.schema.names) != 1 or batch.column(0).null_count != batch.num_rows:
            return False
    return True
