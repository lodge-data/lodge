"""Bounded Arrow loading shared by native relationship dimensions."""

from __future__ import annotations

import math
from collections.abc import Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from decimal import Decimal
from typing import Any

from backend.modules.ontology.tabular_mapping.materialization.native_operation import (
    NativeOperation,
    add_native_cleanup_failure_note,
    execute_native,
)
from backend.modules.ontology.tabular_mapping.materialization.native_store import (
    NativeReductionStore,
)
from backend.modules.ontology.tabular_mapping.materialization.progress import start_stage
from backend.modules.ontology.tabular_mapping.materialization.row_source import RowSource

_PAGE = 5_000
_INVALID = object()
_OPERATIONS = {
    "runtime.relationship_source_dimension": (
        NativeOperation.SOURCE_DIMENSION_PAGE_CREATE,
        NativeOperation.SOURCE_DIMENSION_PAGE_APPEND,
    ),
    "runtime.relationship_target_dimension": (
        NativeOperation.TARGET_DIMENSION_PAGE_CREATE,
        NativeOperation.TARGET_DIMENSION_PAGE_APPEND,
    ),
    "runtime.relationship_target_dimension.requested_distinct": (
        NativeOperation.REQUESTED_DIMENSION_PAGE_CREATE,
        NativeOperation.REQUESTED_DIMENSION_PAGE_APPEND,
    ),
}


def load_dimension(
    store: NativeReductionStore,
    table: str,
    records: Iterable[Mapping[str, Any]],
    *,
    typed_columns: Sequence[str],
    text_columns: Sequence[str],
    source_rows: RowSource,
    runtime_prefix: str,
    invalid_record_error: type[RuntimeError] | None = None,
) -> tuple[int, int]:
    import pyarrow as pa

    types = [store.column_arrow_type(column) for column in typed_columns]
    create_operation, append_operation = _OPERATIONS[runtime_prefix]
    if any(value is None for value in types):
        raise ValueError("native relationship dimension has no Arrow source type")
    schema = pa.schema(
        [
            *(pa.field(column, kind) for column, kind in zip(typed_columns, types, strict=True)),
            *(pa.field(column, pa.string()) for column in text_columns),
        ]
    )
    with _owned_iterator(records) as iterator:
        return _load_pages(
            store,
            table,
            iterator,
            typed_columns=typed_columns,
            types=types,
            schema=schema,
            source_rows=source_rows,
            runtime_prefix=runtime_prefix,
            invalid_record_error=invalid_record_error,
            create_operation=create_operation,
            append_operation=append_operation,
        )


def _load_pages(
    store: NativeReductionStore,
    table: str,
    iterator: Iterator[Mapping[str, Any]],
    *,
    typed_columns: Sequence[str],
    types: Sequence[Any],
    schema: Any,
    source_rows: RowSource,
    runtime_prefix: str,
    invalid_record_error: type[RuntimeError] | None,
    create_operation: NativeOperation,
    append_operation: NativeOperation,
) -> tuple[int, int]:
    import pyarrow as pa

    loaded = False
    item_count = 0
    encoded_bytes = 0
    source_rows.probe()
    while True:
        page = list(_take(iterator, _PAGE))
        if not page:
            source_rows.probe()
            break
        converted = []
        for item in page:
            try:
                row = _coerce_record(item, typed_columns, types)
            except OverflowError as exc:
                if invalid_record_error is None:
                    raise
                raise invalid_record_error(
                    "native relationship dimension contains an incompatible typed value"
                ) from exc
            if row is None:
                if invalid_record_error is not None:
                    raise invalid_record_error(
                        "native relationship dimension contains an incompatible typed value"
                    )
                continue
            converted.append(row)
        if not converted:
            source_rows.probe()
            continue
        load_started = start_stage()
        try:
            arrow = pa.Table.from_pylist(converted, schema=schema)
        except (pa.ArrowInvalid, pa.ArrowTypeError, OverflowError) as exc:
            if invalid_record_error is None:
                raise
            raise invalid_record_error(
                "native relationship dimension contains an incompatible typed value"
            ) from exc
        item_count += arrow.num_rows
        encoded_bytes += arrow.nbytes
        store.connection.register("lodge_dimension_page", arrow)
        try:
            if loaded:
                execute_native(
                    store,
                    append_operation,
                    f"INSERT INTO {table} SELECT * FROM lodge_dimension_page",
                )
            else:
                execute_native(
                    store,
                    create_operation,
                    f"CREATE TABLE {table} AS SELECT * FROM lodge_dimension_page",
                )
        finally:
            store.connection.unregister("lodge_dimension_page")
        source_rows.record_runtime(
            f"{runtime_prefix}.arrow_load", load_started, items=arrow.num_rows
        )
        loaded = True
        source_rows.probe()
    if not loaded:
        arrays = [pa.array([], type=field.type) for field in schema]
        load_started = start_stage()
        store.connection.register(
            "lodge_dimension_page", pa.Table.from_arrays(arrays, schema=schema)
        )
        try:
            execute_native(
                store,
                create_operation,
                f"CREATE TABLE {table} AS SELECT * FROM lodge_dimension_page",
            )
        finally:
            store.connection.unregister("lodge_dimension_page")
        source_rows.record_runtime(f"{runtime_prefix}.arrow_load", load_started, items=0)
    return item_count, encoded_bytes


@contextmanager
def _owned_iterator(
    records: Iterable[Mapping[str, Any]],
) -> Iterator[Iterator[Mapping[str, Any]]]:
    """Close generator-backed inputs without replacing their primary failure."""

    iterator = iter(records)
    failure: BaseException | None = None
    try:
        yield iterator
    except BaseException as exc:
        failure = exc
        raise
    finally:
        close = getattr(iterator, "close", None)
        if close is not None:
            try:
                close()
            except BaseException as cleanup_error:
                if failure is None:
                    raise
                add_native_cleanup_failure_note(failure, cleanup_error)


def _take(iterator: Iterator[Any], size: int) -> Iterator[Any]:
    for _ in range(size):
        try:
            yield next(iterator)
        except StopIteration:
            return


def _coerce_record(
    record: Mapping[str, Any], columns: Sequence[str], types: Sequence[Any]
) -> dict[str, Any] | None:
    converted = dict(record)
    for column, kind in zip(columns, types, strict=True):
        value = _coerce_value(record.get(column), str(kind))
        if value is _INVALID:
            return None
        converted[column] = value
    return converted


def _coerce_value(value: Any, kind: str) -> Any:
    if value is None:
        return None
    if kind.startswith("decimal"):
        return value if isinstance(value, Decimal) and value.is_finite() else _INVALID
    if kind == "string":
        return value if isinstance(value, str) else _INVALID
    if kind == "bool":
        valid = isinstance(value, (bool, int, float)) and value in (0, 1)
        return bool(value) if valid else _INVALID
    if kind.startswith(("int", "uint")):
        if isinstance(value, (bool, int)) or isinstance(value, float) and value.is_integer():
            return int(value)
        return _INVALID
    if kind.startswith(("float", "double")):
        if isinstance(value, (bool, int, float)) and math.isfinite(float(value)):
            return float(value)
    return _INVALID


__all__ = ["load_dimension"]
