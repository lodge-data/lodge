"""Owner-level database operations available to the non-owner runtime role.

The runtime role owns no table, so DDL, TRUNCATE, and ANALYZE go through the
SECURITY DEFINER functions installed by migration 0630. They run inside the
caller's transaction (a failed transform still rolls back its new table) and
validate their arguments in the database, so the runtime can request exactly
these operations and nothing broader.

``VACUUM``, ``REINDEX ... CONCURRENTLY``, and ``CHECKPOINT`` cannot run
inside a function or a transaction, so :func:`maintenance_connection` opens a
short autocommit connection as the schema owner for them. It is for those
maintenance statements only and must never read or write rows on a caller's
behalf; the access contract test pins its call sites.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from functools import lru_cache

from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine, create_engine
from sqlalchemy.orm import Session as OrmSession
from sqlalchemy.pool import NullPool
from sqlmodel import Session

from backend.core.db.urls import owner_database_url
from backend.core.security.sql_safety import quote_ident

Executor = Session | Connection


def create_asset_table(executor: Executor, name: str, columns: Sequence[tuple[str, str]]) -> None:
    """Create the per-asset table ``name`` with ``(column, type)`` definitions."""
    executor.execute(
        text("SELECT lodge_create_asset_table(:name, :columns, :types)"),
        {
            "name": name,
            "columns": [column for column, _ in columns],
            "types": [column_type for _, column_type in columns],
        },
    )


def create_asset_table_as(session: Session, name: str, select_sql: str) -> None:
    """Create the per-asset table ``name`` holding the rows of ``select_sql``.

    ``select_sql`` is user-authored, so it runs only as the runtime role: its
    column types come from an empty temporary table built from it, the owner
    function creates the permanent table with those types, and one
    ``INSERT ... SELECT`` fills it. A SELECT with no columns yields a
    one-column empty table.
    """
    shape = f"lodge_asset_shape_{uuid.uuid4().hex[:16]}"
    session.execute(text(f"CREATE TEMP TABLE {shape} AS ({select_sql}) WITH NO DATA"))
    columns = [
        (column, column_type)
        for column, column_type in session.execute(
            text(
                "SELECT attname, format_type(atttypid, atttypmod) FROM pg_attribute "
                "WHERE attrelid = CAST(:relation AS regclass) AND attnum > 0 "
                "AND NOT attisdropped ORDER BY attnum"
            ),
            {"relation": shape},
        )
    ]
    session.execute(text(f"DROP TABLE {shape}"))
    create_asset_table(session, name, columns or [("_empty", "TEXT")])
    if columns:
        session.execute(
            text(f"INSERT INTO {quote_ident(name)} SELECT * FROM ({select_sql}) AS lodge_source")
        )


def drop_asset_table(executor: Executor, name: str) -> None:
    """Drop the per-asset table ``name`` if it exists."""
    executor.execute(text("SELECT lodge_drop_asset_table(:name)"), {"name": name})


def _dialect_name(executor: Executor) -> str:
    if isinstance(executor, OrmSession):
        return executor.get_bind().dialect.name
    return executor.dialect.name


def analyze_table(executor: Executor, table: str) -> None:
    """Refresh planner statistics for the permanent public table ``table``."""
    if _dialect_name(executor) != "postgresql":
        # Other backends have no roles, so there is no owner to defer to.
        executor.execute(text(f"ANALYZE {quote_ident(table)}"))
        return
    executor.execute(text("SELECT lodge_analyze_table(:table)"), {"table": table})


def truncate_materialization_scratch(executor: Executor) -> bool:
    """Truncate the transient materialization tables if all are empty.

    Returns ``False`` when a recheck under the exclusive lock found rows.
    """
    return bool(
        executor.execute(text("SELECT lodge_truncate_materialization_scratch()")).scalar_one()
    )


@lru_cache(maxsize=4)
def _maintenance_engine(url: str) -> Engine:
    # NullPool: maintenance is rare and must not hold owner connections open.
    return create_engine(url, poolclass=NullPool)


@contextmanager
def maintenance_connection() -> Iterator[Connection]:
    """An autocommit owner connection for VACUUM, REINDEX, and CHECKPOINT only."""
    engine = _maintenance_engine(owner_database_url())
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
        yield connection
