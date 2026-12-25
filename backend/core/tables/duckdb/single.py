"""Single-DataTable DuckDB query helpers."""

from __future__ import annotations

import logging
import uuid
from typing import Any, Optional

from sqlmodel import Session

from backend.core.tables.access.governor import ReadGovernor
from backend.core.tables.duckdb.connection import _load_extensions, _open_connection_with_files
from backend.core.tables.duckdb.storage import (
    _active_arrow_tables,
    _resolve_transaction,
)
from backend.core.tables.duckdb.types import (
    DuckDBQueryError,
    NoLiveTransactionError,
    QueryExecutionError,
    QueryResult,
    _query_result_from_cursor,
    require_select_query,
)
from backend.core.tables.storage.tenant import datatable_storage_scope
from backend.models.tables.data_tables import STORAGE_FORMAT_ICEBERG, DataTable

logger = logging.getLogger(__name__)


def _open_iceberg_connection(
    session: Session,
    datatable: DataTable,
    transaction_id: Optional[uuid.UUID],
    *,
    scan_limit: Optional[int] = None,
    load_spatial: bool = True,
):
    """Open a DuckDB connection with the iceberg DataTable streamed into the
    ``dt`` temp table, then locked down — mirrors ``_open_connection_with_files``
    for the native path. ``_resolve_transaction`` supplies the cross-asset guard
    and the ``iceberg_snapshot_id`` to pin time-travel reads."""
    import duckdb

    from backend.core.tables.iceberg.reader import register_iceberg_datatable

    tx = _resolve_transaction(session, datatable, transaction_id)
    con = duckdb.connect(":memory:")
    try:
        register_iceberg_datatable(
            con,
            alias="dt",
            project_id=datatable.project_id,
            datatable_id=datatable.id,
            tenant_id=datatable.tenant_id,
            snapshot_id=tx.iceberg_snapshot_id,
            limit=scan_limit,
            governor=ReadGovernor.for_snapshot(session, datatable, transaction_id),
        )
        if load_spatial:
            _load_extensions(con)
        con.execute("SET enable_external_access = false")
        return con
    except Exception:
        con.close()
        raise


def query_datatable(
    session: Session,
    datatable: DataTable,
    sql: str,
    *,
    params: Optional[list] = None,
    transaction_id: Optional[uuid.UUID] = None,
    include_internal_columns: bool = False,
    source_columns: list[str] | None = None,
    scan_limit: Optional[int] = None,
    load_spatial: bool = True,
) -> QueryResult:
    """Run a DataTable query under the tenant recorded on the table."""

    with datatable_storage_scope(datatable.tenant_id):
        return _query_datatable(
            session,
            datatable,
            sql,
            params=params,
            transaction_id=transaction_id,
            include_internal_columns=include_internal_columns,
            source_columns=source_columns,
            scan_limit=scan_limit,
            load_spatial=load_spatial,
        )


def _query_datatable(
    session: Session,
    datatable: DataTable,
    sql: str,
    *,
    params: Optional[list] = None,
    transaction_id: Optional[uuid.UUID] = None,
    include_internal_columns: bool = False,
    source_columns: list[str] | None = None,
    scan_limit: Optional[int] = None,
    load_spatial: bool = True,
) -> QueryResult:
    """Run ``sql`` against the DataTable's data via DuckDB.

    The SQL must reference the table by the alias ``dt`` — this
    function registers the resolved transaction's data under that
    name (a native Parquet snapshot, or an Iceberg snapshot streamed
    into a temp table). Callers DO NOT receive the underlying file
    path.

    ``params`` is bound positionally via DuckDB's ``?``
    placeholder. Use it for any user-supplied filter values so
    they don't get lexed as SQL.

    ``transaction_id`` selects a historical transaction for time-
    travel; default reads the live transaction.

    ``scan_limit`` (iceberg only) pushes a row cap into the Iceberg
    scan so a capped read of a huge table doesn't stream every row;
    the native path ignores it (the SQL ``LIMIT`` does the work).

    ``source_columns`` is an optional compiler-owned projection for native
    snapshots. It must include every source column referenced by the query;
    omitted per-file fields retain UNION BY NAME null semantics. It reduces
    column acquisition, while position deletes and SQL filters still run in
    their original order. Iceberg ignores this hint.

    ``load_spatial=False`` skips the DuckDB spatial extension for callers
    whose validated SQL cannot contain spatial functions. Extension loading
    has measurable per-connection cost and may trigger a cold network install;
    the secure default remains enabled for general-purpose queries.

    Errors surface as :class:`DuckDBQueryError`. Callers that need
    to fall back to a legacy Postgres projection should catch
    :class:`NoLiveTransactionError` specifically.
    """
    if datatable.storage_format == STORAGE_FORMAT_ICEBERG:
        con = _open_iceberg_connection(
            session,
            datatable,
            transaction_id,
            scan_limit=scan_limit,
            load_spatial=load_spatial,
        )
    else:
        # Walk active files (data + delete) and apply delete-file
        # position filters before unioning the data files.
        projection: dict[str, Any] = (
            {"columns": source_columns} if source_columns is not None else {}
        )
        arrow_tables = list(_active_arrow_tables(session, datatable, transaction_id, **projection))
        if not arrow_tables:
            raise NoLiveTransactionError(
                f"DataTable {datatable.id} has no active files at the requested snapshot."
            )
        con = _open_connection_with_files(arrow_tables, load_spatial=load_spatial)
    try:
        require_select_query(con, sql)
        cursor = con.execute(sql, params or [])
        return _query_result_from_cursor(
            cursor,
            include_internal_columns=include_internal_columns,
        )
    except DuckDBQueryError:
        raise
    except Exception as exc:
        # Anything that lands here is a SQL execution failure
        # (syntax error, unknown column, type mismatch, DuckDB
        # internal error). Map to QueryExecutionError so
        # tiered_read knows NOT to fall through — running the
        # same bad SQL against the legacy Postgres projection
        # would either succeed against a different schema and
        # return wrong data or fail with a different error
        # message, both worse than a clean propagation.
        # The caller-facing message scrubs the underlying
        # exception text (psycopg2 / duckdb internals leak
        # SQL position metadata + table aliases into the body
        # otherwise); the full traceback stays in the log so
        # operator triage works.
        logger.exception(
            "DuckDB query failed for datatable=%s tx=%s",
            datatable.id,
            transaction_id,
        )
        raise QueryExecutionError(f"Query failed: {type(exc).__name__}") from exc
    finally:
        con.close()


def read_datatable_rows(
    session: Session,
    datatable: DataTable,
    *,
    limit: Optional[int] = None,
    transaction_id: Optional[uuid.UUID] = None,
    include_internal_columns: bool = False,
) -> QueryResult:
    """Convenience wrapper for ``SELECT * FROM dt [LIMIT ?]``.

    The common case for migrating consumers off the live Postgres
    projection; ``read_rows(...)`` in tiered_read calls into here
    when a transaction exists. Behaves like the live SELECT path
    minus the per-asset Postgres table — same shape on the wire,
    different storage tier underneath."""
    if limit is None:
        return query_datatable(
            session,
            datatable,
            "SELECT * FROM dt",
            transaction_id=transaction_id,
            include_internal_columns=include_internal_columns,
        )
    return query_datatable(
        session,
        datatable,
        "SELECT * FROM dt LIMIT ?",
        params=[limit],
        transaction_id=transaction_id,
        include_internal_columns=include_internal_columns,
        scan_limit=limit,
    )
