"""Resolve columns left untyped by an all-null first native file."""

from __future__ import annotations

import uuid
from contextlib import contextmanager
from typing import Any, Iterator

from backend.core.tables.access.scope import ACCESS_TUPLE_COLUMN
from backend.core.tables.duckdb.arrow_nulls import (
    parquet_column_is_all_null,
    unify_schemas_with_nulls,
)
from backend.core.tables.duckdb.merge import (
    _STREAM_TARGET_BATCH_BYTES,
    _batch_rows_for,
    _filter_data_file,
)
from backend.core.tables.storage.tenant import datatable_storage_scope


@contextmanager
def _parquet(stream: Any, index: int) -> Iterator[Any]:
    import pyarrow.parquet as pq

    from backend.core.tables.storage.parquet import _get_backend
    from backend.core.tables.storage.parquet_projection import _SeekableRangeFile

    path = stream._acquired_paths[index]
    if path is not None:
        with pq.ParquetFile(path) as parquet:
            yield parquet
        return
    file = stream._data_files[index]
    with datatable_storage_scope(stream._tenant_id):
        source = None
        try:
            source = _SeekableRangeFile(_get_backend().range_reader(file.parquet_object_key))
            parquet = pq.ParquetFile(source)
        except NotImplementedError:
            if source is not None:
                source.close()
            # Some encrypted backends cannot serve byte ranges. Spill one file
            # at a time rather than loading its contents into memory.
            path = stream._scratch_path / f".schema_{uuid.uuid4().hex}.parquet"
            try:
                stream._fetch_file(file.parquet_object_key, path)
                with pq.ParquetFile(path) as parquet:
                    yield parquet
            finally:
                path.unlink(missing_ok=True)
            return
        except BaseException:
            if source is not None:
                source.close()
            raise
        try:
            with parquet:
                yield parquet
        finally:
            source.close()


def _visible_nulls(
    file: Any, delete_positions: Any, governor: Any, parquet: Any, names: list[str]
) -> dict[str, bool]:
    """Only visible, live values may choose the exposed stream schema."""
    import pyarrow as pa

    present = [name for name in names if name in parquet.schema_arrow.names]
    result = {name: True for name in names}
    if (governor is not None and governor.skips(file)) or not present:
        return result
    deletes = delete_positions.get(file.id)
    if (governor is None or governor.counts_are_exact(file)) and (
        deletes is None or len(deletes) == 0
    ):
        metadata = parquet.metadata
        indices = {}
        if metadata is not None and metadata.num_row_groups:
            group = metadata.row_group(0)
            indices = {group.column(i).path_in_schema: i for i in range(group.num_columns)}
        return {
            name: parquet_column_is_all_null(parquet, name, column_index=indices.get(name))
            for name in present
        } | {name: True for name in names if name not in present}
    columns = list(present)
    if ACCESS_TUPLE_COLUMN in parquet.schema_arrow.names and ACCESS_TUPLE_COLUMN not in columns:
        columns.append(ACCESS_TUPLE_COLUMN)
    position = 0
    for batch in parquet.iter_batches(
        columns=columns, batch_size=_batch_rows_for(parquet, _STREAM_TARGET_BATCH_BYTES)
    ):
        table = pa.Table.from_batches([batch])
        start = position
        position += table.num_rows
        if deletes is not None and len(deletes):
            table = _filter_data_file(file, table, delete_positions, position_offset=start)
        if governor is not None:
            table = governor.apply(table)
        for name in present:
            if name in table.column_names and table.column(name).null_count < table.num_rows:
                result[name] = False
        if all(not result[name] for name in present):
            break
    return result


def reconcile_null_first_schema(stream: Any, schema: Any) -> Any:
    """Resolve ambiguous fields before yielding rows, without rewriting data.

    The usual stream still reads only its first file. Extra footer reads happen
    only if a visible first-file column has no values and later files may give
    it a different type. Range reads avoid downloading entire files; memory is
    bounded when a backend or row-level policy requires a scan.
    """
    import pyarrow as pa

    files = stream._data_files
    if files is None or len(files) < 2:
        return schema
    names = [
        name for name in stream.governor.visible_columns(schema.names) if not name.startswith("__")
    ]
    with _parquet(stream, 0) as first:
        names = [
            name
            for name in names
            if name in first.schema_arrow.names
            and not pa.types.is_null(first.schema_arrow.field(name).type)
        ]
        first_nulls = _visible_nulls(
            files[0], stream._delete_positions, stream.governor, first, names
        )
        candidates = [name for name in names if first_nulls[name]]
        if not candidates:
            return schema
        schemas = [
            pa.schema(
                [
                    first.schema_arrow.field(name)
                    for name in candidates
                    if name in first.schema_arrow.names
                ]
            )
        ]
    nulls = [first_nulls]
    for index, file in enumerate(files[1:], start=1):
        if stream.governor.skips(file):
            continue
        with _parquet(stream, index) as parquet:
            schemas.append(
                pa.schema(
                    [
                        parquet.schema_arrow.field(name)
                        for name in candidates
                        if name in parquet.schema_arrow.names
                    ]
                )
            )
            nulls.append(
                _visible_nulls(file, stream._delete_positions, stream.governor, parquet, candidates)
            )
    if len(schemas) == 1:
        return schema
    resolved = unify_schemas_with_nulls(schemas, lambda index, name: nulls[index][name])
    return pa.schema(
        [resolved.field(field.name) if field.name in resolved.names else field for field in schema],
        metadata=schema.metadata,
    )
