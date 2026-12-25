"""Row shaping for the tiered DataTable readers.

Everything here is the pure "Arrow batch or row dicts in, the public row
shape out" half of :mod:`tiered_read`: internal-column projection, the
per-column row filter, narrow column tuples, and positional row picks. The
tier resolution stays in ``tiered_read``; these helpers must give the SAME
answer whichever tier served the read, because materialization plans over the
narrow scans and then writes the full rows they selected.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, cast

from backend.core.tables.access.governor import ReadGovernor
from backend.core.tables.ingestion.core import is_internal_column
from backend.core.tables.storage.archive import read_parquet_archive
from backend.models.tables.data_tables import DataTable

#: ``column -> predicate over that column's value``. A row passes when every
#: predicate accepts ``row.get(column)``, so a column the source lacks is
#: judged on ``None``, exactly as the row-dict form of the same filter would.
RowPredicates = Mapping[str, Callable[[Any], bool]]


@dataclass(frozen=True)
class _EqualityPredicate:
    """``normalize(value) == expected``, with the operand exposed to Arrow masks.

    The marker lets primitive Arrow columns avoid one Python callback and one
    Python object per row.
    """

    expected: Any
    normalize: Callable[[Any], Any]

    def __call__(self, value: Any) -> bool:
        return self.normalize(value) == self.expected


class NormalizedEqualityPredicate(_EqualityPredicate):
    """Equality under a mapping row filter's ``row_filter_key`` normalizer only.

    Its Arrow mask folds case, surrounding spaces, and integral text exactly
    as ``row_filter_key`` does, whatever ``normalize`` is given. Any other
    normalizer needs :class:`ExactEqualityPredicate`.
    """


class ExactEqualityPredicate(_EqualityPredicate):
    """Equality that keeps case, surrounding spaces, and leading zeros.

    For finding a stored row by its identity. ``normalize`` must leave text,
    integers, and nulls unchanged; every other type goes through it per row.
    """


def public_column_names(names: Iterable[Any], *, include_internal_columns: bool) -> list[str]:
    return [
        str(name) for name in names if include_internal_columns or not is_internal_column(str(name))
    ]


def read_archive(
    datatable: DataTable,
    limit: int | None,
    *,
    governor: ReadGovernor,
    offset: int = 0,
    include_internal_columns: bool = False,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Read up to ``limit`` rows from the parquet archive. Pulls
    the full DataFrame because the local + S3 backends don't
    support partial reads in the object-storage abstraction; slicing in
    pandas is the simple correct answer for cold-storage reads.

    Empty archive returns ``([], [])`` — the caller decides what
    "no rows AND no schema" means. For the preview endpoint a
    reasonable interpretation is "the archive captured an empty
    table"; for downstream tools that may matter differently."""
    df = governor.apply_frame(read_parquet_archive(datatable))
    if offset or limit is not None:
        stop = None if limit is None else offset + limit
        df = df.iloc[offset:stop]
    if not include_internal_columns:
        df = df[[column for column in df.columns if not is_internal_column(str(column))]]
    columns = [str(column) for column in df.columns]
    # ``DataFrame.to_dict(orient="records")`` materializes one dict
    # per row using the column index as keys. Numeric values come
    # back as numpy scalars — the JSON encoder downstream needs
    # native Python types, so coerce here once rather than at
    # every caller. Coerce NaN → None (parquet preserves NaN for
    # missing values; JSON has no NaN).
    raw = df.to_dict(orient="records")
    rows: list[dict[str, Any]] = []
    for r in raw:
        coerced: dict[str, Any] = {}
        for k, v in r.items():
            if hasattr(v, "item"):  # numpy scalar
                coerced[k] = v.item()
            elif isinstance(v, float) and math.isnan(v):
                coerced[k] = None
            else:
                coerced[k] = v
        rows.append(coerced)
    return rows, columns


def arrow_table_to_rows(
    table: Any,
    *,
    include_internal_columns: bool,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Convert an Arrow snapshot into the public row-read shape.

    ``select`` before ``to_pylist``, deliberately. The previous form called
    ``table.to_pylist()`` -- decoding EVERY column, internal ones included --
    and then rebuilt every row into a second dict, so two complete copies of
    the table existed as Python objects at once. For a large, wide
    table that is gigabytes each, enough to exhaust the host's memory.

    Projecting first decodes only the wanted columns and produces the final
    dicts directly. ``column_names`` is derived from ``table.column_names``
    just above, so the projection can never reference a missing column and
    the result is row-for-row identical to the old comprehension.
    """
    column_names = public_column_names(
        table.column_names, include_internal_columns=include_internal_columns
    )
    rows: list[dict[str, Any]] = table.select(column_names).to_pylist()
    return rows, column_names


def filter_arrow_table(table: Any, predicates: RowPredicates) -> Any:
    """Keep the rows of ``table`` that every predicate accepts.

    Only the filter columns are decoded to Python; the mask is applied in
    Arrow, so rows the mapping does not want are never built as dicts. A
    predicate sees precisely the value ``row.get(column)`` would have carried,
    so this is the row-dict filter moved earlier, not a reinterpretation.
    """
    import pyarrow as pa
    import pyarrow.compute as pc

    compute = cast(Any, pc)

    if not predicates or table.num_rows == 0:
        return table
    mask: Any | None = None
    for column, predicate in predicates.items():
        array = table.column(column) if column in table.column_names else None
        column_mask = None
        if isinstance(predicate, NormalizedEqualityPredicate):
            column_mask = _native_normalized_equality_mask(
                array, predicate.expected, table.num_rows
            )
        elif isinstance(predicate, ExactEqualityPredicate):
            column_mask = _native_exact_mask(array, predicate.expected)
        if column_mask is None:
            values = array.to_pylist() if array is not None else [None] * table.num_rows
            column_mask = pa.array(
                [bool(predicate(value)) for value in values],
                type=pa.bool_(),
            )
        mask = column_mask if mask is None else compute.and_(mask, column_mask)
    return table.filter(mask)


def _native_exact_mask(array: Any, expected: Any) -> Any | None:
    """The Arrow mask for a text, integer, or null identity, or ``None`` for other types."""
    import pyarrow.compute as pc
    import pyarrow.types as pt

    if array is None:
        return None
    is_text = pt.is_string(array.type) or pt.is_large_string(array.type)
    is_integer = pt.is_integer(array.type)
    compute = cast(Any, pc)
    if expected is None and (is_text or is_integer):
        return compute.is_null(array)
    if (type(expected) is str and is_text) or (type(expected) is int and is_integer):
        try:
            return compute.fill_null(compute.equal(array, expected), False)
        except (TypeError, ValueError, OverflowError):
            return None
    return None


def _native_normalized_equality_mask(array: Any, expected: Any, length: int) -> Any | None:
    """Build an exact Arrow mask for primitive ``row_filter_key`` equality."""

    import pyarrow as pa
    import pyarrow.compute as pc
    import pyarrow.types as pt

    compute = cast(Any, pc)

    if array is None:
        return pa.array([expected is None] * length, type=pa.bool_())
    value_type = array.type
    if expected is None:
        return compute.is_null(array)
    if isinstance(expected, bool):
        if pt.is_boolean(value_type):
            return compute.fill_null(compute.equal(array, expected), False)
        if pt.is_string(value_type) or pt.is_large_string(value_type):
            normalized = compute.utf8_lower(compute.utf8_trim_whitespace(array))
            return compute.fill_null(
                compute.equal(normalized, "true" if expected else "false"),
                False,
            )
        return pa.array([False] * length, type=pa.bool_())
    if isinstance(expected, str):
        if pt.is_integer(value_type):
            try:
                integer_number = int(expected)
            except ValueError:
                return pa.array([False] * length, type=pa.bool_())
            if str(integer_number) != expected:
                return pa.array([False] * length, type=pa.bool_())
            return compute.fill_null(
                compute.equal(compute.cast(array, pa.string()), expected),
                False,
            )
        if pt.is_floating(value_type):
            try:
                float_number = float(expected)
            except ValueError:
                return pa.array([False] * length, type=pa.bool_())
            if math.isnan(float_number):
                return compute.fill_null(compute.is_nan(array), False)
            normalized = str(int(float_number)) if float_number.is_integer() else str(float_number)
            if normalized != expected:
                return pa.array([False] * length, type=pa.bool_())
            return compute.fill_null(compute.equal(array, float_number), False)
        if pt.is_string(value_type) or pt.is_large_string(value_type):
            normalized = compute.utf8_lower(compute.utf8_trim_whitespace(array))
            try:
                integer = int(expected)
            except ValueError:
                return compute.fill_null(compute.equal(normalized, expected), False)
            if str(integer) != expected:
                return compute.fill_null(compute.equal(normalized, expected), False)
            absolute = abs(integer)
            if integer == 0:
                pattern = r"^-?0+(?:\.0+)?$"
            elif integer < 0:
                pattern = rf"^-0*{absolute}(?:\.0+)?$"
            else:
                pattern = rf"^0*{absolute}(?:\.0+)?$"
            return compute.fill_null(compute.match_substring_regex(normalized, pattern), False)
        return None
    if pt.is_binary(value_type) or pt.is_large_binary(value_type):
        return compute.fill_null(compute.equal(array, expected), False)
    try:
        return compute.fill_null(compute.equal(array, expected), False)
    except (TypeError, ValueError, OverflowError):
        # Nested/mixed values retain the exact Python normalizer semantics.
        return None


def filter_rows(rows: Iterable[dict[str, Any]], predicates: RowPredicates) -> list[dict[str, Any]]:
    """The row-dict form of :func:`filter_arrow_table`."""
    if not predicates:
        return list(rows)
    return [
        row
        for row in rows
        if all(predicate(row.get(column)) for column, predicate in predicates.items())
    ]


def arrow_column_tuples(table: Any, columns: Sequence[str]) -> list[tuple[Any, ...]]:
    """One tuple per row holding ``columns`` in order, ``None`` where absent.

    Reads through ``to_pylist`` per column, so each value is the object the
    same cell would carry in a row dict -- identity hashing over these tuples
    agrees with hashing over the dicts.
    """
    if not columns:
        return [()] * table.num_rows
    arrays = [
        table.column(column).to_pylist()
        if column in table.column_names
        else [None] * table.num_rows
        for column in columns
    ]
    return list(zip(*arrays))


def row_column_tuples(
    rows: Iterable[dict[str, Any]], columns: Sequence[str]
) -> list[tuple[Any, ...]]:
    """The row-dict form of :func:`arrow_column_tuples`."""
    return [tuple(row.get(column) for column in columns) for row in rows]


def rows_at_positions(
    batches: Iterable[list[dict[str, Any]]], positions: Sequence[int]
) -> list[dict[str, Any]]:
    """The rows at ``positions`` (indices into the flattened batches), ascending.

    Positions past the end are simply not returned; a caller that derived
    them from a pass over the same stream never asks for one.
    """
    wanted = sorted(set(positions))
    picked: list[dict[str, Any]] = []
    cursor = 0
    offset = 0
    for batch in batches:
        end = offset + len(batch)
        while cursor < len(wanted) and wanted[cursor] < end:
            picked.append(batch[wanted[cursor] - offset])
            cursor += 1
        if cursor >= len(wanted):
            break
        offset = end
    return picked


def arrow_rows_at_positions(
    batches: Iterable[Any], positions: Sequence[int]
) -> list[dict[str, Any]]:
    """The Arrow form of :func:`rows_at_positions`: only picked rows become dicts."""
    wanted = sorted(set(positions))
    picked: list[dict[str, Any]] = []
    cursor = 0
    offset = 0
    for table in batches:
        end = offset + table.num_rows
        local: list[int] = []
        while cursor < len(wanted) and wanted[cursor] < end:
            local.append(wanted[cursor] - offset)
            cursor += 1
        if local:
            picked.extend(table.take(local).to_pylist())
        if cursor >= len(wanted):
            break
        offset = end
    return picked


__all__ = [
    "ExactEqualityPredicate",
    "RowPredicates",
    "arrow_column_tuples",
    "arrow_rows_at_positions",
    "arrow_table_to_rows",
    "filter_arrow_table",
    "filter_rows",
    "public_column_names",
    "read_archive",
    "row_column_tuples",
    "rows_at_positions",
]
