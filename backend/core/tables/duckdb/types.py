"""Shared result and error types for DuckDB table queries."""

from __future__ import annotations

from typing import Any, NamedTuple

from backend.core.tables.ingestion.core import is_internal_column


class DuckDBQueryError(Exception):
    """Base class for DuckDB-on-Parquet failures. Distinct from
    generic ``Exception`` so callers can map to their own
    HTTP/domain error without inspecting duckdb internals.

    The subclass tells the caller WHY the query failed and
    therefore whether falling back to a different storage tier
    is safe:

    - :class:`NoLiveTransactionError` and
      :class:`BlobUnavailableError` mean "the requested data is
      not available via DuckDB" — falling through to a legacy
      Postgres projection is a valid recovery if one exists.
    - :class:`QueryExecutionError` means "the SQL itself failed"
      (syntax error, unknown column, type mismatch). The same
      SQL run against a different schema would either return
      wrong-but-plausible data or a different error. Tier
      fall-through MUST NOT happen on these — propagate the
      error to the caller so the bad query surfaces.
    """


class NoLiveTransactionError(DuckDBQueryError):
    """The DataTable has no ``live_transaction_id`` pointer.
    Either it predates the transactional storage layer or every
    transaction has been pruned. Tier fall-through is the
    correct response for legacy DataTables; the fall-through can
    be retired entirely once every row has a transaction."""


class BlobUnavailableError(DuckDBQueryError):
    """The transaction row exists but the parquet blob couldn't
    be retrieved (object-storage outage, deleted blob, decode
    failure). Distinct from a query execution error so
    ``tiered_read`` can decide whether to fall through —
    typically yes, because the legacy Postgres projection may
    still have the rows."""


class QueryExecutionError(DuckDBQueryError):
    """DuckDB rejected the SQL: syntax error, unknown column,
    type mismatch, etc. ``tiered_read`` MUST NOT swallow this
    and fall through to a different tier — running the same
    bad SQL against the legacy Postgres schema would either
    return wrong data or a different error message, neither of
    which surfaces the underlying bug to the caller."""


def require_select_query(connection: Any, sql: str) -> None:
    """Reject writes to Iceberg's registered temp tables and stacked statements."""
    import duckdb

    try:
        statements = connection.extract_statements(sql)
    except duckdb.Error as exc:
        raise QueryExecutionError(f"Query failed: {type(exc).__name__}") from exc
    if len(statements) != 1 or statements[0].type != duckdb.StatementType.SELECT:
        raise QueryExecutionError("DataTable queries must be one SELECT statement")


def fetch_arrow_result(cursor: Any, *, max_rows: int | None) -> Any:
    """Fetch a DuckDB result as an Arrow table, stopping after ``max_rows``.

    ``max_rows=None`` fetches the full result. A cap streams record batches
    and stops pulling once the cap is reached, so a preview of a large
    result does not materialize every row.
    """
    if max_rows is None:
        return cursor.fetch_arrow_table()
    if max_rows < 1:
        raise ValueError("max_rows must be positive")
    import pyarrow as pa

    reader = cursor.to_arrow_reader(batch_size=max_rows)
    batches = []
    fetched = 0
    for batch in reader:
        batches.append(batch)
        fetched += batch.num_rows
        if fetched >= max_rows:
            break
    return pa.Table.from_batches(batches, schema=reader.schema).slice(0, max_rows)


class QueryResult(NamedTuple):
    """The rows + columns a DuckDB query returned.

    ``columns`` is the column order DuckDB reported, which is the
    SELECT-list order (or DataFrame column order for a
    ``SELECT *``). ``rows`` is one dict per output row keyed by
    column name. Values are native Python types — DuckDB returns
    ints/floats/strings/bools/datetimes/None, not numpy scalars,
    so callers don't need the JSON-encoder coercion the existing
    ``read_parquet_archive`` path needs."""

    rows: list[dict[str, Any]]
    columns: list[str]


def _query_result_from_cursor(
    cursor: Any,
    *,
    include_internal_columns: bool = False,
) -> QueryResult:
    """Materialize a DuckDB cursor into the public row/column shape.

    Internal columns live in Parquet so product workflows can address
    durable row identity, but they should not leak from broad user
    queries such as ``SELECT *``. Callers that intentionally select an
    internal column can either alias it or opt in here.
    """
    description = cursor.description or []
    cursor_columns = [str(d[0]) for d in description]
    visible_indexes = [
        index
        for index, column in enumerate(cursor_columns)
        if include_internal_columns or not is_internal_column(str(column))
    ]
    columns = [cursor_columns[index] for index in visible_indexes]
    raw_rows = cursor.fetchall()
    rows = [
        {column: raw_row[index] for index, column in zip(visible_indexes, columns)}
        for raw_row in raw_rows
    ]
    return QueryResult(rows=rows, columns=columns)
