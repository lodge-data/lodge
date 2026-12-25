"""Shared datatable column-statistics service.

This module establishes one backend surface for the evaluator
work:

- ``unique`` needs null/distinct/duplicate counts.
- ``range`` needs min/max against typed column values.
- ``regex`` needs representative non-null samples.
- ``referential_integrity`` needs missing-key counts and samples
  across two tables.

The live read path runs through DuckDB-on-Parquet:
``open_duckdb_session`` registers each DataTable under its
``pg_table_name`` so the aggregate SELECTs reference the same
identifier the schema metadata uses. When no live transaction can
serve the read, the cold-storage archive tier aggregates in
memory.

The service is intentionally backend-internal. Evaluator code
imports these helpers rather than each open-coding its own SQL
and archive fallback paths.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from sqlmodel import Session

if TYPE_CHECKING:
    import pyarrow as pa

from backend.core.security.sql_safety import (
    is_valid_data_table_name,
    quote_ident,
    validate_identifier,
)
from backend.core.tables.duckdb import (
    DuckDBQueryError,
    DuckDBSession,
    open_duckdb_session,
)
from backend.core.tables.duckdb.storage import read_datatable_arrow
from backend.core.tables.storage.tiered_read import read_rows
from backend.models.tables.data_tables import DataTable
from backend.modules.quality.column_stats_common import (
    ColumnDataSource,
)
from backend.modules.quality.column_stats_common import (
    normalize_scalar as _normalize_scalar,
)
from backend.modules.quality.column_stats_common import (
    stable_distinct_key as _stable_distinct_key,
)
from backend.modules.quality.column_stats_referential import (
    ReferentialIntegrityStatistics,
)
from backend.modules.quality.column_stats_referential import (
    archive_referential_statistics as _archive_referential_statistics,
)
from backend.modules.quality.column_stats_referential import (
    duckdb_referential_statistics as _duckdb_referential_statistics,
)

DEFAULT_SAMPLE_LIMIT = 20
MAX_SAMPLE_LIMIT = 100
MAX_SAMPLE_ROWS = 50_000
MAX_SAMPLE_CELLS = 5_000_000


class ColumnStatsError(ValueError):
    """Raised when a caller requests stats for an invalid table/column."""


class TableSampleBudgetExceeded(ColumnStatsError):
    """The requested table sample exceeds the server's resource budget."""


def validate_sample_limit(sample_limit: int) -> None:
    if type(sample_limit) is not int or not 1 <= sample_limit <= MAX_SAMPLE_LIMIT:
        raise TableSampleBudgetExceeded(f"sample_limit must be between 1 and {MAX_SAMPLE_LIMIT}")


@dataclass(frozen=True)
class ColumnStatistics:
    """Typed statistics for one datatable column."""

    column_name: str
    data_source: ColumnDataSource
    row_count: int
    non_null_count: int
    null_count: int
    distinct_non_null_count: int
    duplicate_non_null_count: int
    min_value: Any | None
    max_value: Any | None
    sample_values: list[Any]
    duplicate_value_sample: list[Any]


def _validate_datatable(datatable: DataTable) -> None:
    if not is_valid_data_table_name(datatable.pg_table_name):
        raise ColumnStatsError(
            "Refusing to read datatable "
            f"{datatable.id}: unsafe pg_table_name {datatable.pg_table_name!r}"
        )


def _resolve_column_name(datatable: DataTable, column_name: str) -> str:
    validate_identifier(column_name, "column name")
    known = {
        entry.get("name")
        for entry in (datatable.columns or [])
        if isinstance(entry, dict) and isinstance(entry.get("name"), str)
    }
    if column_name not in known:
        raise ColumnStatsError(
            f"Column {column_name!r} is not registered on datatable {datatable.id}."
        )
    return column_name


def _probe_source(session: Session, datatable: DataTable) -> ColumnDataSource:
    _validate_datatable(datatable)
    return read_rows(session, datatable, limit=1).source


def _aggregate_sql(quoted_table: str, quoted_column: str) -> str:
    return (
        f"SELECT COUNT(*) AS row_count, "
        f"COUNT({quoted_column}) AS non_null_count, "
        f"COUNT(DISTINCT {quoted_column}) AS distinct_non_null_count, "
        f"MIN({quoted_column}) AS min_value, "
        f"MAX({quoted_column}) AS max_value "
        f"FROM {quoted_table}"
    )


def _samples_sql(quoted_table: str, quoted_column: str) -> str:
    """DuckDB uses positional ``?`` for the LIMIT bind."""
    return (
        f"SELECT DISTINCT {quoted_column} AS sample_value "
        f"FROM {quoted_table} "
        f"WHERE {quoted_column} IS NOT NULL "
        f"ORDER BY {quoted_column} "
        f"LIMIT ?"
    )


def _duplicates_sql(quoted_table: str, quoted_column: str) -> str:
    return (
        f"SELECT {quoted_column} AS duplicate_value "
        f"FROM {quoted_table} "
        f"WHERE {quoted_column} IS NOT NULL "
        f"GROUP BY {quoted_column} "
        f"HAVING COUNT(*) > 1 "
        f"ORDER BY COUNT(*) DESC, {quoted_column} "
        f"LIMIT ?"
    )


def _column_stats_from_results(
    column_name: str,
    *,
    data_source: ColumnDataSource,
    aggregate_row: dict[str, Any],
    sample_rows: list[dict[str, Any]],
    duplicate_rows: list[dict[str, Any]],
) -> ColumnStatistics:
    """Shared post-processing: turn aggregate + sample dicts into
    the typed ColumnStatistics."""
    row_count = int(aggregate_row["row_count"])
    non_null_count = int(aggregate_row["non_null_count"])
    distinct_non_null_count = int(aggregate_row["distinct_non_null_count"])
    return ColumnStatistics(
        column_name=column_name,
        data_source=data_source,
        row_count=row_count,
        non_null_count=non_null_count,
        null_count=row_count - non_null_count,
        distinct_non_null_count=distinct_non_null_count,
        duplicate_non_null_count=non_null_count - distinct_non_null_count,
        min_value=_normalize_scalar(aggregate_row["min_value"]),
        max_value=_normalize_scalar(aggregate_row["max_value"]),
        sample_values=[_normalize_scalar(row["sample_value"]) for row in sample_rows],
        duplicate_value_sample=[
            _normalize_scalar(row["duplicate_value"]) for row in duplicate_rows
        ],
    )


def _duckdb_column_statistics(
    session: Session,
    datatable: DataTable,
    column_name: str,
    *,
    sample_limit: int,
) -> ColumnStatistics:
    """Run the column-stats aggregates via DuckDB-on-Parquet.

    The DataTable is registered under its ``pg_table_name`` so the
    SELECTs reference the same identifier the Postgres path uses.
    All three queries (aggregate, samples, duplicates) share a
    single ``DuckDBSession`` so the parquet blob is decoded once,
    the connection is opened once, and the registered view is
    reused across the three calls — three separate
    ``query_multi_table`` calls would have decoded the blob 3×."""
    quoted_table = quote_ident(datatable.pg_table_name)
    quoted_column = quote_ident(column_name)
    with open_duckdb_session(session, [datatable]) as duck:
        aggregate = duck.query(_aggregate_sql(quoted_table, quoted_column))
        samples = duck.query(
            _samples_sql(quoted_table, quoted_column),
            params=[sample_limit],
        )
        duplicates = duck.query(
            _duplicates_sql(quoted_table, quoted_column),
            params=[sample_limit],
        )
    return _column_stats_from_results(
        column_name,
        data_source="transaction",
        aggregate_row=aggregate.rows[0],
        sample_rows=samples.rows,
        duplicate_rows=duplicates.rows,
    )


def _archive_column_statistics(
    rows: list[dict[str, Any]],
    column_name: str,
    *,
    sample_limit: int,
) -> ColumnStatistics:
    values = [_normalize_scalar(row.get(column_name)) for row in rows]
    non_null_values = [value for value in values if value is not None]
    distinct_keys: set[tuple[str, str]] = set()
    distinct_values: list[Any] = []
    counts: dict[tuple[str, str], int] = {}
    by_key: dict[tuple[str, str], Any] = {}
    for value in non_null_values:
        key = _stable_distinct_key(value)
        counts[key] = counts.get(key, 0) + 1
        by_key.setdefault(key, value)
        if key not in distinct_keys:
            distinct_keys.add(key)
            distinct_values.append(value)
    duplicate_values = [by_key[key] for key, count in counts.items() if count > 1][:sample_limit]
    return ColumnStatistics(
        column_name=column_name,
        data_source="archive",
        row_count=len(values),
        non_null_count=len(non_null_values),
        null_count=len(values) - len(non_null_values),
        distinct_non_null_count=len(distinct_values),
        duplicate_non_null_count=len(non_null_values) - len(distinct_values),
        min_value=min(non_null_values) if non_null_values else None,
        max_value=max(non_null_values) if non_null_values else None,
        sample_values=distinct_values[:sample_limit],
        duplicate_value_sample=duplicate_values,
    )


def read_datatable_sample(session: Session, datatable: DataTable, *, row_cap: int) -> "pa.Table":
    """The first ``row_cap`` rows of a DataTable as Arrow.

    ``read_datatable_arrow`` stops decoding native files once the cap is met
    and pushes the limit into an Iceberg scan, so the cost scales with the
    sample, not the table.
    """

    if type(row_cap) is not int or row_cap < 1:
        raise ColumnStatsError("row_cap must be a positive integer")
    column_count = max(1, len(datatable.columns or []))
    if row_cap > MAX_SAMPLE_ROWS or row_cap * column_count > MAX_SAMPLE_CELLS:
        raise TableSampleBudgetExceeded("table sample exceeds its row or cell budget")
    _validate_datatable(datatable)
    return read_datatable_arrow(session, datatable, row_cap=row_cap)


def _wide_aggregate_sql(quoted_table: str, quoted_columns: list[str]) -> str:
    selects = ["COUNT(*) AS row_count"]
    for index, quoted in enumerate(quoted_columns):
        selects.append(f"COUNT({quoted}) AS non_null_{index}")
        selects.append(f"COUNT(DISTINCT {quoted}) AS distinct_{index}")
        selects.append(f"MIN({quoted}) AS min_{index}")
        selects.append(f"MAX({quoted}) AS max_{index}")
    return f"SELECT {', '.join(selects)} FROM {quoted_table}"


@dataclass(frozen=True)
class SampledColumnStatistics:
    """Statistics per column, and the columns whose queries failed with why."""

    stats: dict[str, ColumnStatistics]
    errors: dict[str, str]


def _column_from_wide(
    duck: DuckDBSession,
    *,
    quoted_table: str,
    column_name: str,
    quoted_column: str,
    aggregate_row: dict[str, Any],
    sample_limit: int,
) -> ColumnStatistics:
    samples = duck.query(_samples_sql(quoted_table, quoted_column), params=[sample_limit])
    duplicates = duck.query(_duplicates_sql(quoted_table, quoted_column), params=[sample_limit])
    return _column_stats_from_results(
        column_name,
        data_source="transaction",
        aggregate_row=aggregate_row,
        sample_rows=samples.rows,
        duplicate_rows=duplicates.rows,
    )


def sampled_column_statistics(
    duck: DuckDBSession,
    *,
    alias: str,
    column_names: list[str],
    sample_limit: int = DEFAULT_SAMPLE_LIMIT,
) -> SampledColumnStatistics:
    """Column statistics for many columns of one already-registered sample.

    The per-column path opens a session and decodes the table each time;
    for a 689-column table that is 689 full reads. Here the caller reads a
    bounded sample once (``read_datatable_sample``), registers it, and the
    aggregates for every column come from one wide pass. A column DuckDB
    cannot aggregate (an incomparable type, say) fails the wide pass, so
    the aggregates then run per column and only that column is reported as
    failed. Counts describe the sample.
    """

    validate_sample_limit(sample_limit)
    if not column_names:
        return SampledColumnStatistics(stats={}, errors={})
    for column_name in column_names:
        validate_identifier(column_name, "column name")
    quoted_table = quote_ident(alias)
    quoted = {name: quote_ident(name) for name in column_names}
    aggregates: dict[str, dict[str, Any]] = {}
    errors: dict[str, str] = {}
    try:
        wide = duck.query(_wide_aggregate_sql(quoted_table, list(quoted.values()))).rows[0]
        for index, name in enumerate(column_names):
            aggregates[name] = {
                "row_count": wide["row_count"],
                "non_null_count": wide[f"non_null_{index}"],
                "distinct_non_null_count": wide[f"distinct_{index}"],
                "min_value": wide[f"min_{index}"],
                "max_value": wide[f"max_{index}"],
            }
    except DuckDBQueryError:
        for name in column_names:
            try:
                aggregates[name] = duck.query(_aggregate_sql(quoted_table, quoted[name])).rows[0]
            except DuckDBQueryError as exc:
                errors[name] = str(exc)
    stats: dict[str, ColumnStatistics] = {}
    for name, aggregate_row in aggregates.items():
        try:
            stats[name] = _column_from_wide(
                duck,
                quoted_table=quoted_table,
                column_name=name,
                quoted_column=quoted[name],
                aggregate_row=aggregate_row,
                sample_limit=sample_limit,
            )
        except DuckDBQueryError as exc:
            errors[name] = str(exc)
    return SampledColumnStatistics(stats=stats, errors=errors)


def compute_column_statistics(
    session: Session,
    datatable: DataTable,
    column_name: str,
    *,
    sample_limit: int = DEFAULT_SAMPLE_LIMIT,
) -> ColumnStatistics:
    """Return null/distinct/min-max/sample stats for one column.

    Source tier:
    - ``transaction``: DuckDB-on-Parquet (default for any DataTable
      with a ``live_transaction_id``).
    - ``archive``: cold-storage Parquet read; in-memory aggregation.
    """
    validate_sample_limit(sample_limit)
    column_name = _resolve_column_name(datatable, column_name)
    source = _probe_source(session, datatable)
    if source == "transaction":
        try:
            return _duckdb_column_statistics(
                session,
                datatable,
                column_name,
                sample_limit=sample_limit,
            )
        except DuckDBQueryError as exc:
            raise ColumnStatsError(str(exc)) from exc
    rows = read_rows(session, datatable, limit=None).rows
    return _archive_column_statistics(rows, column_name, sample_limit=sample_limit)


def compute_referential_integrity_statistics(
    session: Session,
    source_datatable: DataTable,
    source_column: str,
    target_datatable: DataTable,
    target_column: str,
    *,
    sample_limit: int = DEFAULT_SAMPLE_LIMIT,
) -> ReferentialIntegrityStatistics:
    """Return source-vs-target missing-key counts and samples.

    Tier dispatch:
    - Both DataTables on the ``transaction`` tier (default for any
      DataTable materialised into Parquet storage): DuckDB-on-Parquet
      runs the LEFT JOIN inside DuckDB.
    - Any other combination: in-memory aggregation via the
      archive-style helper, with the actual tier of each side
      preserved in the response.
    """
    validate_sample_limit(sample_limit)
    source_column = _resolve_column_name(source_datatable, source_column)
    target_column = _resolve_column_name(target_datatable, target_column)
    source_data_source = _probe_source(session, source_datatable)
    target_data_source = _probe_source(session, target_datatable)
    if source_data_source == "transaction" and target_data_source == "transaction":
        try:
            return _duckdb_referential_statistics(
                session,
                source_datatable,
                source_column,
                target_datatable,
                target_column,
                sample_limit=sample_limit,
            )
        except DuckDBQueryError as exc:
            raise ColumnStatsError(str(exc)) from exc
    source_rows = read_rows(session, source_datatable, limit=None).rows
    target_rows = read_rows(session, target_datatable, limit=None).rows
    return _archive_referential_statistics(
        source_rows,
        source_column,
        target_rows,
        target_column,
        source_data_source=source_data_source,
        target_data_source=target_data_source,
        sample_limit=sample_limit,
    )


__all__ = [
    "ColumnDataSource",
    "ColumnStatistics",
    "ColumnStatsError",
    "DEFAULT_SAMPLE_LIMIT",
    "ReferentialIntegrityStatistics",
    "compute_column_statistics",
    "compute_referential_integrity_statistics",
]
