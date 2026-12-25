"""Fast, consistently mapped DuckDB queries for ontology time-series reads."""

from __future__ import annotations

import logging
import uuid
from typing import Any

from sqlmodel import Session

from backend.core.tables.duckdb import (
    DuckDBQueryError,
    NoLiveTransactionError,
    QueryExecutionError,
    QueryResult,
    query_datatable,
)
from backend.models.tables.data_tables import DataTable
from backend.modules.ontology.timeseries.sql import TimeSeriesReadError

logger = logging.getLogger(__name__)


def query_timeseries_datatable(
    session: Session,
    datatable: DataTable,
    sql: str,
    *,
    params: list[Any],
    transaction_id: uuid.UUID | None = None,
    source_columns: list[str] | None = None,
) -> QueryResult:
    """Execute compiler-owned time-series SQL without spatial initialization."""

    snapshot_options: dict[str, Any] = {}
    if transaction_id is not None:
        snapshot_options["transaction_id"] = transaction_id
    if source_columns is not None:
        snapshot_options["source_columns"] = source_columns
    try:
        return query_datatable(
            session,
            datatable,
            sql,
            params=params,
            load_spatial=False,
            **snapshot_options,
        )
    except NoLiveTransactionError as exc:
        raise TimeSeriesReadError("gone", "The DataTable has no live snapshot to query.") from exc
    except (QueryExecutionError, DuckDBQueryError) as exc:
        # The driver's text names tables, columns and SQL. It belongs in the
        # log, not in a response body a map renders as a banner.
        logger.warning("time-series read failed datatable_id=%s: %s", datatable.id, exc)
        raise TimeSeriesReadError(
            "query_failed", "The location history source could not be read."
        ) from exc


__all__ = ["query_timeseries_datatable"]
