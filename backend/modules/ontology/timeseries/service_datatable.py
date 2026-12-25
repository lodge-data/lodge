"""Bounded batched DataTable reads for merged scalar time-series refs."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import datetime
from typing import Any

from sqlmodel import Session

from backend.models.tables.data_tables import DataTable
from backend.modules.ontology.timeseries.sql import (
    TimeSeriesReadError,
    naive_utc_bound,
    safe_identifier,
    timestamp_expression,
)


def read_ref_batch(
    session: Session,
    *,
    refs: list[Any],
    start: datetime,
    end: datetime,
    granularity: str,
    limit: int,
    granularity_buckets: Mapping[Any, str],
    query_datatable: Callable[..., Any],
    coerce_value: Callable[[Any, str], Any],
) -> tuple[list[dict[str, Any]], bool]:
    """Read compatible refs in one materialized, bounded DuckDB query."""

    if not refs:
        return [], False
    first = refs[0]
    datatable = session.get(DataTable, first.datatable_id)
    if datatable is None or datatable.archived_at is not None:
        raise TimeSeriesReadError(
            "gone", "The DataTable backing this time-series property is gone."
        )
    if datatable.project_id != first.project_id:
        raise TimeSeriesReadError(
            "gone", "The time-series ref points outside the entity's project."
        )
    timestamp_column = safe_identifier(first.timestamp_column, kind="timestamp column")
    ts_expr = timestamp_expression(datatable, timestamp_column)
    source_columns: set[str] = {timestamp_column}
    ref_parts: list[tuple[Any, str]] = []
    for ref in refs:
        if ref.datatable_id != first.datatable_id or ref.timestamp_column != first.timestamp_column:
            raise ValueError("incompatible refs passed to read_ref_batch")
        if ref.project_id != datatable.project_id:
            raise TimeSeriesReadError(
                "gone", "The time-series ref points outside the entity's project."
            )
        value_column = safe_identifier(ref.value_column, kind="value column")
        source_columns.add(value_column)
        source_columns.update(
            safe_identifier(column, kind="identity column")
            for column in (ref.identity_filter or {})
        )
        ref_parts.append((ref, value_column))
    from backend.modules.ontology.timeseries.cache_read import cached_points

    cached = cached_points(
        session,
        refs=refs,
        start=start,
        end=end,
        granularity=granularity,
        limit=limit,
    )
    if cached is not None:
        return cached, len(cached) > limit
    value_and_identity_columns = sorted(source_columns - {timestamp_column})
    aliases = {
        column: f"source_col_{index}" for index, column in enumerate(value_and_identity_columns)
    }
    selected_columns = ", ".join(
        [f"{ts_expr} AS source_ts"]
        + [f"dt.{column} AS {aliases[column]}" for column in value_and_identity_columns]
    )
    sql = (
        f"WITH source AS MATERIALIZED (SELECT {selected_columns} FROM dt "
        f"WHERE {ts_expr} >= ? AND {ts_expr} <= ?) "
    )
    params: list[Any] = [naive_utc_bound(start), naive_utc_bound(end)]
    branches: list[str] = []
    for source_index, (ref, value_column) in enumerate(ref_parts):
        predicates: list[str] = []
        bound_identity: list[Any] = []
        for column, value in sorted((ref.identity_filter or {}).items()):
            safe_column = safe_identifier(column, kind="identity column")
            alias = aliases[safe_column]
            if value is None:
                predicates.append(f"s.{alias} IS NULL")
            else:
                predicates.append(f"s.{alias} = ?")
                bound_identity.append(value)
        where = f" WHERE {' AND '.join(predicates)}" if predicates else ""
        value = f"s.{aliases[value_column]}"
        if granularity == "raw":
            selected = f"s.source_ts AS ts, {value} AS value"
        else:
            aggregate = (
                f"AVG(TRY_CAST({value} AS DOUBLE))"
                if ref.value_type == "number"
                else f"arg_max({value}, s.source_ts)"
            )
            selected = (
                f"time_bucket({granularity_buckets[granularity]}, s.source_ts) AS ts, "
                f"{aggregate} AS value"
            )
        branch_source = (
            f"SELECT {selected} FROM source AS s{where} "
            + ("GROUP BY ts " if granularity != "raw" else "")
            + f"ORDER BY ts ASC LIMIT {limit + 1}"
        )
        branches.append(
            f"SELECT ts, value, {source_index} AS source_idx FROM ("
            f"{branch_source}) AS source_{source_index}"
        )
        params.extend(bound_identity)
    merged_sql = (
        sql
        + "SELECT ts, value, source_idx FROM ("
        + " UNION ALL ".join(branches)
        + f") AS merged ORDER BY ts ASC, source_idx ASC LIMIT {limit + 1}"
    )
    rows = query_datatable(
        session,
        datatable,
        merged_sql,
        params=params,
        source_columns=sorted(source_columns),
    ).rows
    points: list[dict[str, Any]] = []
    for row in rows:
        source_index = int(row["source_idx"])
        ref = refs[source_index]
        if row.get("ts") is not None:
            points.append(
                {
                    "timestamp": row["ts"],
                    "value": coerce_value(row.get("value"), ref.value_type),
                    "source_ref_id": str(ref.id),
                }
            )
    return points, len(rows) > limit


__all__ = ["read_ref_batch"]
