"""Referential-integrity statistics helpers for datatable quality rules."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlmodel import Session

from backend.core.security.sql_safety import quote_ident
from backend.core.tables.duckdb import open_duckdb_session
from backend.models.tables.data_tables import DataTable
from backend.modules.quality.column_stats_common import (
    ColumnDataSource,
    normalize_scalar,
    stable_distinct_key,
)


@dataclass(frozen=True)
class ReferentialIntegrityStatistics:
    """Coverage of source-column values against a target column."""

    source_column: str
    target_column: str
    source_data_source: ColumnDataSource
    target_data_source: ColumnDataSource
    checked_row_count: int
    missing_row_count: int
    missing_distinct_count: int
    missing_value_sample: list[Any]


def ref_aggregate_sql(
    source_table: str, source_col: str, target_table: str, target_col: str
) -> str:
    return (
        f"WITH source_rows AS ("
        f"  SELECT {source_col} AS value "
        f"  FROM {source_table} "
        f"  WHERE {source_col} IS NOT NULL"
        f"), missing_rows AS ("
        f"  SELECT s.value "
        f"  FROM source_rows s "
        f"  LEFT JOIN {target_table} t ON s.value = t.{target_col} "
        f"  WHERE t.{target_col} IS NULL"
        f"), missing_distinct AS ("
        f"  SELECT DISTINCT value FROM missing_rows"
        f") "
        f"SELECT "
        f"  (SELECT COUNT(*) FROM source_rows) AS checked_row_count, "
        f"  (SELECT COUNT(*) FROM missing_rows) AS missing_row_count, "
        f"  (SELECT COUNT(*) FROM missing_distinct) AS missing_distinct_count"
    )


def ref_sample_sql(
    source_table: str,
    source_col: str,
    target_table: str,
    target_col: str,
) -> str:
    return (
        f"SELECT DISTINCT s.{source_col} AS missing_value "
        f"FROM {source_table} s "
        f"LEFT JOIN {target_table} t ON s.{source_col} = t.{target_col} "
        f"WHERE s.{source_col} IS NOT NULL AND t.{target_col} IS NULL "
        f"ORDER BY s.{source_col} "
        f"LIMIT ?"
    )


def ref_stats_from_results(
    source_column: str,
    target_column: str,
    *,
    source_data_source: ColumnDataSource,
    target_data_source: ColumnDataSource,
    aggregate_row: dict[str, Any],
    sample_rows: list[dict[str, Any]],
) -> ReferentialIntegrityStatistics:
    return ReferentialIntegrityStatistics(
        source_column=source_column,
        target_column=target_column,
        source_data_source=source_data_source,
        target_data_source=target_data_source,
        checked_row_count=int(aggregate_row["checked_row_count"]),
        missing_row_count=int(aggregate_row["missing_row_count"]),
        missing_distinct_count=int(aggregate_row["missing_distinct_count"]),
        missing_value_sample=[normalize_scalar(row["missing_value"]) for row in sample_rows],
    )


def duckdb_referential_statistics(
    session: Session,
    source_datatable: DataTable,
    source_column: str,
    target_datatable: DataTable,
    target_column: str,
    *,
    sample_limit: int,
) -> ReferentialIntegrityStatistics:
    """Run referential-integrity aggregates via DuckDB-on-Parquet."""
    source_table = quote_ident(source_datatable.pg_table_name)
    target_table = quote_ident(target_datatable.pg_table_name)
    source_col = quote_ident(source_column)
    target_col = quote_ident(target_column)
    with open_duckdb_session(session, [source_datatable, target_datatable]) as duck:
        aggregate = duck.query(
            ref_aggregate_sql(source_table, source_col, target_table, target_col)
        )
        samples = duck.query(
            ref_sample_sql(source_table, source_col, target_table, target_col),
            params=[sample_limit],
        )
    return ref_stats_from_results(
        source_column,
        target_column,
        source_data_source="transaction",
        target_data_source="transaction",
        aggregate_row=aggregate.rows[0],
        sample_rows=samples.rows,
    )


def archive_referential_statistics(
    source_rows: list[dict[str, Any]],
    source_column: str,
    target_rows: list[dict[str, Any]],
    target_column: str,
    *,
    source_data_source: ColumnDataSource,
    target_data_source: ColumnDataSource,
    sample_limit: int,
) -> ReferentialIntegrityStatistics:
    target_keys = {
        stable_distinct_key(value)
        for value in (normalize_scalar(row.get(target_column)) for row in target_rows)
        if value is not None
    }
    checked_values = [
        normalize_scalar(row.get(source_column))
        for row in source_rows
        if row.get(source_column) is not None
    ]
    missing_rows: list[Any] = []
    missing_distinct_keys: set[tuple[str, str]] = set()
    missing_distinct_values: list[Any] = []
    for value in checked_values:
        key = stable_distinct_key(value)
        if key in target_keys:
            continue
        missing_rows.append(value)
        if key not in missing_distinct_keys:
            missing_distinct_keys.add(key)
            missing_distinct_values.append(value)
    return ReferentialIntegrityStatistics(
        source_column=source_column,
        target_column=target_column,
        source_data_source=source_data_source,
        target_data_source=target_data_source,
        checked_row_count=len(checked_values),
        missing_row_count=len(missing_rows),
        missing_distinct_count=len(missing_distinct_values),
        missing_value_sample=missing_distinct_values[:sample_limit],
    )
