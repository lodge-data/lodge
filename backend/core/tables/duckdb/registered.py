"""Disk-backed SQL execution over sequentially acquired Arrow inputs."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Iterable
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING

from backend.core.security.sql_safety import quote_ident
from backend.core.tables.duckdb.connection import _load_extensions
from backend.core.tables.duckdb.types import (
    QueryExecutionError,
    fetch_arrow_result,
    require_select_query,
)

if TYPE_CHECKING:
    import pyarrow as pa

logger = logging.getLogger(__name__)


def query_registered_arrow_inputs(
    sql: str,
    arrow_inputs: Iterable[tuple[str, "pa.Table | pa.RecordBatchReader"]],
    *,
    params: list | None = None,
    max_rows: int | None = None,
) -> "pa.Table":
    """Stage each complete input on disk before advancing its source iterator.

    A reader can be consumed only once. Persisting it also makes self-joins
    and repeated references stable without retaining all decoded source rows.
    The DuckDB buffer budget excludes the returned Arrow result; callers still
    own output materialization. Scratch is private to this execution and is
    removed on success or failure. ``max_rows`` caps the returned result
    (debug previews); ``None`` returns every row.
    """
    import duckdb
    import pyarrow as pa

    with TemporaryDirectory(prefix="lodge-sql-") as scratch:
        con = duckdb.connect(
            str(Path(scratch) / "inputs.duckdb"),
            config={"memory_limit": "512MB", "threads": "1"},
        )
        try:
            con.execute("SET preserve_insertion_order = false")
            _load_extensions(con)
            seen_names: set[str] = set()
            for name, arrow in arrow_inputs:
                if name.casefold() in seen_names:
                    raise QueryExecutionError(f"Duplicate registered input name: {name!r}")
                seen_names.add(name.casefold())
                staging_name = f"__lodge_input_{uuid.uuid4().hex}"
                # Consume authenticated readers on their caller's Python thread.
                # DuckDB's Arrow callback thread has no request ContextVars and
                # must never perform governed database reads or collect evidence.
                initial = (
                    arrow
                    if isinstance(arrow, pa.Table)
                    else pa.Table.from_batches([], schema=arrow.schema)
                )
                con.register(staging_name, initial)
                try:
                    con.execute(
                        f"CREATE TABLE {quote_ident(name)} AS "
                        f"SELECT * FROM {quote_ident(staging_name)}"
                    )
                finally:
                    con.unregister(staging_name)
                if isinstance(arrow, pa.RecordBatchReader):
                    for batch in arrow:
                        con.register(staging_name, pa.Table.from_batches([batch]))
                        try:
                            con.execute(
                                f"INSERT INTO {quote_ident(name)} "
                                f"SELECT * FROM {quote_ident(staging_name)}"
                            )
                        finally:
                            con.unregister(staging_name)
            if not seen_names:
                raise QueryExecutionError(
                    "query_registered_arrow_inputs requires at least one input."
                )
            # Only the operator-owned staging above can touch disk. User SQL
            # retains the same external-file/network lockdown as other readers.
            con.execute("SET enable_external_access = false")
            try:
                require_select_query(con, sql)
                return fetch_arrow_result(con.execute(sql, params or []), max_rows=max_rows)
            except Exception as exc:
                logger.exception("DuckDB registered-input query failed")
                raise QueryExecutionError(f"Query failed: {type(exc).__name__}") from exc
        finally:
            con.close()
