"""Multi-DataTable DuckDB sessions and registered-input queries."""

from __future__ import annotations

import logging
import uuid
from contextlib import contextmanager
from typing import TYPE_CHECKING, Iterator, Optional

from sqlmodel import Session

from backend.core.security.sql_safety import is_valid_data_table_name
from backend.core.tables.access.governor import ReadGovernor
from backend.core.tables.duckdb.connection import _load_extensions, register_arrow_files
from backend.core.tables.duckdb.storage import _active_arrow_tables
from backend.core.tables.duckdb.types import (
    DuckDBQueryError,
    NoLiveTransactionError,
    QueryExecutionError,
    QueryResult,
    _query_result_from_cursor,
    fetch_arrow_result,
    require_select_query,
)
from backend.core.tables.storage.tenant import datatable_storage_scope
from backend.models.tables.data_tables import STORAGE_FORMAT_ICEBERG, DataTable
from backend.models.tables.transactions import DataTableTransaction

if TYPE_CHECKING:
    import duckdb
    import pyarrow as pa

logger = logging.getLogger(__name__)


def _register_datatables(
    con: "duckdb.DuckDBPyConnection",
    session: Session,
    datatables: list[DataTable],
    transaction_overrides: Optional[dict[uuid.UUID, uuid.UUID]],
) -> None:
    """Register each DataTable under its ``pg_table_name`` on ``con`` BEFORE the
    external-access lockdown: native tables as a view over their active files,
    iceberg tables streamed into a temp table (see
    ``register_iceberg_datatable``). Resolves each transaction up front so a
    missing / cross-asset id surfaces with context, and rejects duplicate
    aliases.

    Object storage is tenant-prefixed in production. Bind the one tenant shared
    by every registered table before any native Parquet or Iceberg read, and
    reject mixed-tenant input instead of letting a caller switch scope while
    building one query session.

    The native branch registers the *active file set*, not the resolved
    transaction's blob. Those coincide only for snapshot commits: an append or
    upsert transaction owns just its own delta, so registering
    ``tx.parquet_object_key`` would expose only the most recent batch of an
    append-built table — a connector that streamed thousands of rows across
    many batches would answer ``SELECT count(*)`` with the final batch's row
    count, and short a JOIN silently, while reporting success. This mirrors
    what ``query_datatable`` does for single-table reads."""
    tenant_ids = {datatable.tenant_id for datatable in datatables}
    if len(tenant_ids) != 1:
        raise QueryExecutionError(
            "A DuckDB session cannot register DataTables from different tenant scopes."
        )

    with datatable_storage_scope(tenant_ids.pop()):
        _register_datatables_in_scope(
            con,
            session,
            datatables,
            transaction_overrides,
        )


def _register_datatables_in_scope(
    con: "duckdb.DuckDBPyConnection",
    session: Session,
    datatables: list[DataTable],
    transaction_overrides: Optional[dict[uuid.UUID, uuid.UUID]],
) -> None:
    """Register tables after their shared tenant scope has been bound."""

    from backend.core.tables.iceberg.reader import register_iceberg_datatable

    # Each input uses the same principal, with tuples restricted to its project.
    # A foreign-project tuple embedded in a file cannot authorize one of its rows.
    governors = ReadGovernor.for_tables(session, datatables)
    seen_names: set[str] = set()
    for dt in datatables:
        governor = governors[dt.id]
        if dt.pg_table_name in seen_names:
            raise QueryExecutionError(
                f"Duplicate pg_table_name in registration list: {dt.pg_table_name!r}"
            )
        seen_names.add(dt.pg_table_name)
        tx = _resolve_transaction_for_register(session, dt, transaction_overrides)
        if dt.storage_format == STORAGE_FORMAT_ICEBERG:
            register_iceberg_datatable(
                con,
                alias=dt.pg_table_name,
                project_id=dt.project_id,
                datatable_id=dt.id,
                tenant_id=dt.tenant_id,
                snapshot_id=tx.iceberg_snapshot_id,
                governor=governor,
            )
            continue
        # ``_resolve_transaction_for_register`` already validated any override
        # (missing / cross-asset ids raise there). Pass the raw override —
        # ``None`` keeps the cheap HEAD path instead of walking commit
        # timestamps for a snapshot we know is the live one.
        override_id = (
            transaction_overrides.get(dt.id) if transaction_overrides is not None else None
        )
        arrow_tables = list(_active_arrow_tables(session, dt, override_id, governor=governor))
        if not arrow_tables:
            raise NoLiveTransactionError(
                f"DataTable {dt.id} ({dt.pg_table_name!r}) has no active data files "
                f"at transaction {tx.id}; cannot register for DuckDB query."
            )
        register_arrow_files(con, dt.pg_table_name, arrow_tables)


class DuckDBSession:
    """Wraps a DuckDB connection that already has DataTables
    registered as views. Lets a caller run multiple SQL queries
    against the same registered views without paying the blob-
    decode + connection-open cost per query.

    Use via :func:`open_duckdb_session`; do not construct
    directly. The session is single-use and is closed by its
    context manager — calling ``query`` after the context exits
    raises a clean error.

    All queries are subject to the same ``enable_external_access
    =false`` lockdown that single-shot ``query_multi_table``
    applies."""

    def __init__(self, con: "duckdb.DuckDBPyConnection") -> None:
        self._con = con

    def register_arrow(self, alias: str, table: "pa.Table") -> None:
        """Expose an in-memory Arrow table under ``alias``, a DataTable name."""

        if not is_valid_data_table_name(alias):
            raise QueryExecutionError(f"Refusing to register unsafe alias {alias!r}")
        self._con.register(alias, table)

    def query(
        self,
        sql: str,
        params: Optional[list] = None,
        *,
        include_internal_columns: bool = False,
    ) -> QueryResult:
        try:
            require_select_query(self._con, sql)
            cursor = self._con.execute(sql, params or [])
            return _query_result_from_cursor(
                cursor,
                include_internal_columns=include_internal_columns,
            )
        except DuckDBQueryError:
            raise
        except Exception as exc:
            logger.exception("DuckDB session query failed")
            raise QueryExecutionError(f"Query failed: {type(exc).__name__}") from exc


@contextmanager
def open_duckdb_arrow_session(alias: str, table: "pa.Table") -> Iterator["DuckDBSession"]:
    """A locked-down session over an Arrow table the caller already holds.

    For callers that read a bounded sample themselves (``read_datatable_arrow``
    with ``row_cap``) and want to run many queries against it. Registering
    in-memory Arrow needs no external access, so ``register_arrow`` keeps
    working after the lockdown and a profiler can add tables as it goes.
    """

    import duckdb

    con = duckdb.connect(":memory:")
    try:
        duck = DuckDBSession(con)
        duck.register_arrow(alias, table)
        _load_extensions(con)
        con.execute("SET enable_external_access = false")
        yield duck
    finally:
        con.close()


@contextmanager
def open_duckdb_session(
    session: Session,
    datatables: list[DataTable],
    *,
    transaction_overrides: Optional[dict[uuid.UUID, uuid.UUID]] = None,
) -> Iterator[DuckDBSession]:
    """Open a DuckDB connection with ``datatables`` registered
    under their ``pg_table_name`` aliases.

    Use this when the caller runs multiple queries against the
    same set of DataTables — column-stats fires aggregate +
    samples + duplicates queries against one column; a
    single-shot ``query_multi_table`` would decode the same
    Parquet blob 3× and open 3 DuckDB connections. The session
    decodes once, opens once, runs all three queries against
    the registered views, and closes once.

    ``transaction_overrides`` pins per-DataTable reads at a
    historical commit (see :func:`_resolve_transaction_for_register`).

    Same registration + lockdown contract as
    ``query_multi_table``: the registration happens before the
    lockdown so the legitimate path is unaffected, and any
    follow-up SQL that tries to read external files is rejected
    with PermissionException."""
    if not datatables:
        raise QueryExecutionError(
            "open_duckdb_session requires at least one DataTable to register."
        )

    import duckdb

    con = duckdb.connect(":memory:")
    try:
        _register_datatables(con, session, datatables, transaction_overrides)
        _load_extensions(con)
        con.execute("SET enable_external_access = false")
        yield DuckDBSession(con)
    finally:
        con.close()


def _resolve_transaction_for_register(
    session: Session,
    dt: DataTable,
    transaction_overrides: Optional[dict[uuid.UUID, uuid.UUID]],
) -> DataTableTransaction:
    """Pick which transaction to register a DataTable's parquet from.

    With ``transaction_overrides=None`` (the default), the live
    transaction is used. Per-table entries in the override dict pin
    the registration at a historical commit; the checkout-aware
    agent path uses this to make a SELECT see rows as of the user's
    checked-out branch's head.

    Entries are validated the same way ``_resolve_transaction`` does
    for single-table reads: missing rows raise
    :class:`DuckDBQueryError`; cross-table ids — a key/value where
    the transaction belongs to a different DataTable — are rejected
    so a malformed override dict can't sneak rows from another
    asset into a query.
    """
    target_id = transaction_overrides.get(dt.id) if transaction_overrides is not None else None
    if target_id is None:
        if dt.live_transaction_id is None:
            raise NoLiveTransactionError(
                f"DataTable {dt.id} ({dt.pg_table_name}) has no live "
                "transaction; cannot register for DuckDB query."
            )
        target_id = dt.live_transaction_id
    tx = session.get(DataTableTransaction, target_id)
    # Keep the two failure modes distinct in the error message —
    # the override dict might come from a corrupted checkout row,
    # so operators triaging need to know which transaction id was
    # looked up and whether it was missing or cross-asset.
    if tx is None:
        raise DuckDBQueryError(
            f"Transaction {target_id} not found for DataTable {dt.id} ({dt.pg_table_name!r})."
        )
    if tx.datatable_id != dt.id:
        raise DuckDBQueryError(
            f"Transaction {target_id} does not belong to DataTable {dt.id} ({dt.pg_table_name!r})."
        )
    return tx


def query_multi_table_arrow(
    session: Session,
    sql: str,
    datatables: list[DataTable],
    *,
    params: Optional[list] = None,
    transaction_overrides: Optional[dict[uuid.UUID, uuid.UUID]] = None,
    max_rows: Optional[int] = None,
) -> "pa.Table":
    """Run ``sql`` against the registered DataTables and return
    the result as a pyarrow Table, capped at ``max_rows`` when given.

    For callers that want to round-trip the result back into
    storage (CTAS) — emitting Arrow avoids the
    list[dict] → DataFrame → COPY triple-materialisation that
    a naive ``query_multi_table().rows`` -> ``pd.DataFrame``
    pipeline pays at the MAX_ROWS cap (~400 MB peak for a
    500k-row × 10-column result; 3× copies live at peak).

    Same registration + lockdown contract as
    :func:`query_multi_table`. ``transaction_overrides`` lets the
    caller pin per-DataTable reads at a historical commit (see
    :func:`_resolve_transaction_for_register`)."""
    if not datatables:
        raise QueryExecutionError(
            "query_multi_table_arrow requires at least one DataTable to register."
        )

    import duckdb

    con = duckdb.connect(":memory:")
    try:
        _register_datatables(con, session, datatables, transaction_overrides)
        _load_extensions(con)
        con.execute("SET enable_external_access = false")
        try:
            require_select_query(con, sql)
            cursor = con.execute(sql, params or [])
            # Materialise the result as an Arrow Table (columnar), not
            # a lazy RecordBatchReader, so the caller can branch on row
            # count + convert to pandas in one step.
            return fetch_arrow_result(cursor, max_rows=max_rows)
        except DuckDBQueryError:
            raise
        except Exception as exc:
            logger.exception(
                "DuckDB multi-table query (arrow) failed (%d tables registered)",
                len(datatables),
            )
            raise QueryExecutionError(f"Query failed: {type(exc).__name__}") from exc
    finally:
        con.close()


def query_multi_table(
    session: Session,
    sql: str,
    datatables: list[DataTable],
    *,
    params: Optional[list] = None,
    transaction_overrides: Optional[dict[uuid.UUID, uuid.UUID]] = None,
) -> QueryResult:
    """Run ``sql`` with multiple DataTables registered as DuckDB views.

    Each DataTable is registered under its ``pg_table_name`` so the
    SQL can reference tables exactly as it would against the legacy
    Postgres projection — no SQL rewriting required for the agent's
    ``query_project_sql`` / ``exec_project_sql`` tools to migrate.

    Every passed DataTable must have a ``live_transaction_id``; we
    refuse to register a legacy table because the function would
    silently miss rows for any table the caller forgot to fully
    upgrade. Callers that need the legacy fallback should use
    ``backend.core.tables.storage.tiered_read.read_rows`` per-table.

    ``transaction_overrides`` pins per-DataTable reads at a historical
    commit instead of the live transaction. The agent SQL tool wires
    this through so a user checked out to branch X of table T sees
    rows as of X's head_transaction_id.

    Errors land as :class:`QueryExecutionError` for SQL/runtime
    failures and :class:`BlobUnavailableError` for object-storage
    or decode issues — same taxonomy as ``query_datatable`` so
    callers don't need to switch on whether one or many tables
    were involved.
    """
    if not datatables:
        raise QueryExecutionError("query_multi_table requires at least one DataTable to register.")

    import duckdb

    con = duckdb.connect(":memory:")
    try:
        # Register every table BEFORE locking down — the lockdown
        # blocks file/HTTP access; in-memory Arrow registration and
        # the iceberg temp-table stream are not gated by it, but the
        # ordering is what we test in
        # test_legitimate_query_still_works_after_lockdown.
        _register_datatables(con, session, datatables, transaction_overrides)
        _load_extensions(con)
        con.execute("SET enable_external_access = false")
        try:
            require_select_query(con, sql)
            cursor = con.execute(sql, params or [])
            return _query_result_from_cursor(cursor)
        except DuckDBQueryError:
            raise
        except Exception as exc:
            logger.exception(
                "DuckDB multi-table query failed (%d tables registered)",
                len(datatables),
            )
            raise QueryExecutionError(f"Query failed: {type(exc).__name__}") from exc
    finally:
        con.close()
