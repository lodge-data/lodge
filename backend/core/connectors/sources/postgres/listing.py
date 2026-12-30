"""List the tables a database sign-in can read, so a person can choose from them.

Runs before a connection is saved, with what the person just typed. It reads the
catalog only, never a row of a table.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from backend.core.connectors.sources.postgres.session import open_read_only

#: Most tables one listing returns; ``more`` says there were others.
MAX_TABLES = 2000

_INTEGER_TYPES = ("integer", "bigint", "smallint")

# Partitions are left out: their rows are read through the partitioned table.
# Materialized views are left out: information_schema, which a sync reads the
# columns from, does not list them.
_TABLES_SQL = """
SELECT n.nspname, c.relname, c.reltuples::bigint, c.relkind IN ('v', 'f') AS is_view,
  ARRAY(
    SELECT a.attname::text FROM pg_attribute a
    WHERE a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped
    ORDER BY a.attnum
  ) AS columns,
  ARRAY(
    SELECT format_type(a.atttypid, NULL) FROM pg_attribute a
    WHERE a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped
    ORDER BY a.attnum
  ) AS types,
  ARRAY(
    SELECT a.attname::text FROM pg_index i
    JOIN pg_attribute a ON a.attrelid = i.indrelid AND a.attnum = ANY (i.indkey)
    WHERE i.indrelid = c.oid AND i.indisprimary
  ) AS primary_key
FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE c.relkind IN ('r', 'p', 'v', 'f') AND NOT c.relispartition
  AND n.nspname NOT IN ('pg_catalog', 'information_schema') AND n.nspname NOT LIKE 'pg\\_%%'
  AND has_schema_privilege(n.oid, 'USAGE') AND has_table_privilege(c.oid, 'SELECT')
ORDER BY n.nspname, c.relname
LIMIT %s
"""


@dataclass(frozen=True)
class DatabaseTable:
    schema: str
    name: str
    #: The database's own estimate; ``None`` for a view or a table never analyzed.
    rows: int | None
    columns: list[str]
    #: Whether a sync can tell which rows are new (``cursor_column``).
    can_sync: bool


def cursor_column(
    columns: list[tuple[str, str]], primary_key: str | list[str] | None
) -> str | None:
    """The column a sync follows to find new rows, or ``None`` when there is none.

    ``updated_at``, then ``created_at``, then a whole-number key: ``id``, or a
    primary key of one whole-number column, whatever it is called.
    """

    types = dict(columns)
    for name in ("updated_at", "created_at"):
        if name in types:
            return name
    key = primary_key if isinstance(primary_key, str) else None
    for name in ("id", key):
        if name is not None and types.get(name) in _INTEGER_TYPES:
            return name
    return None


def list_tables(config: dict[str, Any], password: str) -> tuple[list[DatabaseTable], bool]:
    """The tables this sign-in can read, and whether there were more than fit."""

    connection = open_read_only(
        host=config["host"],
        port=int(config.get("port") or 5432),
        database=config["database"],
        username=config["username"],
        password=password,
    )
    try:
        with connection.cursor() as cursor:
            cursor.execute(_TABLES_SQL, (MAX_TABLES + 1,))
            found = cursor.fetchall()
    finally:
        connection.close()
    tables = []
    for schema, name, rows, is_view, columns, types, primary_key in found[:MAX_TABLES]:
        key = primary_key[0] if len(primary_key) == 1 else None
        tables.append(
            DatabaseTable(
                schema=schema,
                name=name,
                rows=None if is_view or rows < 0 else int(rows),
                columns=list(columns),
                can_sync=cursor_column(list(zip(columns, types, strict=True)), key) is not None,
            )
        )
    return tables, len(found) > MAX_TABLES


__all__ = ["MAX_TABLES", "DatabaseTable", "cursor_column", "list_tables"]
