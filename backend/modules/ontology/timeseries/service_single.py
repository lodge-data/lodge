"""Read one live or evidence-pinned DataTable time-series source."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlmodel import Session

from backend.models.tables.data_tables import DataTable
from backend.modules.ontology.timeseries.sql import (
    TimeSeriesReadError,
    build_identity_where,
    naive_utc_bound,
    safe_identifier,
    timestamp_expression,
)

if TYPE_CHECKING:
    from backend.modules.ontology.timeseries.service import Granularity, TimeSeriesRead


def _read_single_ref(
    session: Session,
    *,
    ref: Any,
    start: datetime,
    end: datetime,
    granularity: Granularity,
    limit: int,
    transaction_id: uuid.UUID | None = None,
) -> TimeSeriesRead:
    """Read one source ref's slice of a timeline."""
    from backend.modules.ontology.timeseries.service import (
        GRANULARITY_BUCKETS,
        TimeSeriesRead,
        _coerce_value,
        query_datatable,
    )

    datatable = session.get(DataTable, ref.datatable_id)
    if datatable is None or datatable.archived_at is not None:
        raise TimeSeriesReadError(
            "gone", "The DataTable backing this time-series property is gone."
        )
    if datatable.project_id != ref.project_id:
        # The ref is the single trust link between an entity and a table;
        # only the materializer writes refs, but a future ref-writing bug
        # must not become a cross-project data read.
        raise TimeSeriesReadError(
            "gone", "The time-series ref points outside the entity's project."
        )

    ts_col = safe_identifier(ref.timestamp_column, kind="timestamp column")
    val_col = safe_identifier(ref.value_column, kind="value column")
    if transaction_id is not None:
        source_schema = datatable.model_copy(update={"columns": ref.schema_snapshot})
    else:
        source_schema = datatable
    ts_expr = timestamp_expression(source_schema, ts_col)
    where_clauses = [f"{ts_expr} >= ?", f"{ts_expr} <= ?"]
    params: list[Any] = [naive_utc_bound(start), naive_utc_bound(end)]
    identity_clause, identity_params = build_identity_where(ref.identity_filter or {})
    if identity_clause:
        where_clauses.append(identity_clause)
        params.extend(identity_params)
    where_sql = " AND ".join(where_clauses)

    if granularity == "raw":
        sql = (
            f"SELECT {ts_expr} AS ts, dt.{val_col} AS value FROM dt "
            f"WHERE {where_sql} "
            f"ORDER BY ts ASC LIMIT ?"
        )
    else:
        bucket = GRANULARITY_BUCKETS[granularity]
        if ref.value_type == "number":
            agg = f"AVG(TRY_CAST(dt.{val_col} AS DOUBLE))"
        else:
            agg = f"arg_max(dt.{val_col}, {ts_expr})"
        sql = (
            f"SELECT time_bucket({bucket}, {ts_expr}) AS ts, "
            f"{agg} AS value FROM dt "
            f"WHERE {where_sql} "
            f"GROUP BY ts ORDER BY ts ASC LIMIT ?"
        )
    params.append(limit + 1)

    from backend.modules.ontology.timeseries.cache_read import cached_points

    points = (
        None
        if transaction_id is not None
        else cached_points(
            session,
            refs=[ref],
            start=start,
            end=end,
            granularity=granularity,
            limit=limit,
        )
    )
    if points is not None:
        truncated = len(points) > limit
        points = points[:limit]
    else:
        result = query_datatable(
            session,
            datatable,
            sql,
            params=params,
            source_columns=list(
                dict.fromkeys(
                    [
                        ref.timestamp_column,
                        ref.value_column,
                        *(ref.identity_filter or {}),
                    ]
                )
            ),
            **({"transaction_id": transaction_id} if transaction_id is not None else {}),
        )

        rows = list(result.rows)
        truncated = len(rows) > limit
        rows = rows[:limit]
        points = [
            {
                "timestamp": row["ts"],
                "value": _coerce_value(row["value"], ref.value_type),
                "source_ref_id": str(ref.id),
            }
            for row in rows
            if row.get("ts") is not None
        ]
    return TimeSeriesRead(
        entity_id=ref.entity_id,
        property_name=ref.property_name,
        datatable_id=ref.datatable_id,
        timestamp_column=ref.timestamp_column,
        value_column=ref.value_column,
        source_kind="datatable",
        value_type=ref.value_type,
        granularity=granularity,
        start=start,
        end=end,
        point_count=len(points),
        truncated=truncated,
        points=points,
    )
