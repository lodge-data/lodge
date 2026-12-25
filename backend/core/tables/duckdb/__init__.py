"""Public package surface for DuckDB-backed DataTable queries."""

from __future__ import annotations

from backend.core.tables.duckdb.binds import named_to_positional_binds
from backend.core.tables.duckdb.connection import (
    _load_extensions,
    _open_connection_with_files,
)
from backend.core.tables.duckdb.export import arrow_table_to_ipc_bytes, write_datatable_parquet
from backend.core.tables.duckdb.merge import _filter_data_file, parquet_uncompressed_bytes
from backend.core.tables.duckdb.registered import query_registered_arrow_inputs
from backend.core.tables.duckdb.session import (
    DuckDBSession,
    _resolve_transaction_for_register,
    open_duckdb_arrow_session,
    open_duckdb_session,
    query_multi_table,
    query_multi_table_arrow,
)
from backend.core.tables.duckdb.single import query_datatable, read_datatable_rows
from backend.core.tables.duckdb.storage import (
    _load_arrow_table,
    _load_delete_positions,
    _resolve_active_files,
    _resolve_transaction,
    read_datatable_arrow,
)
from backend.core.tables.duckdb.types import (
    BlobUnavailableError,
    DuckDBQueryError,
    NoLiveTransactionError,
    QueryExecutionError,
    QueryResult,
    _query_result_from_cursor,
)

__all__ = [
    "BlobUnavailableError",
    "DuckDBQueryError",
    "DuckDBSession",
    "NoLiveTransactionError",
    "QueryExecutionError",
    "QueryResult",
    "_filter_data_file",
    "_load_arrow_table",
    "_load_delete_positions",
    "_load_extensions",
    "_open_connection_with_files",
    "_query_result_from_cursor",
    "_resolve_active_files",
    "_resolve_transaction",
    "_resolve_transaction_for_register",
    "arrow_table_to_ipc_bytes",
    "named_to_positional_binds",
    "open_duckdb_arrow_session",
    "open_duckdb_session",
    "query_datatable",
    "query_multi_table",
    "query_multi_table_arrow",
    "query_registered_arrow_inputs",
    "parquet_uncompressed_bytes",
    "read_datatable_arrow",
    "write_datatable_parquet",
    "read_datatable_rows",
]
