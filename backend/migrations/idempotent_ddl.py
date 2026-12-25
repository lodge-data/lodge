"""Plain DDL that a re-run migration can repeat.

A migration with an autocommit block (``ensure_index_concurrently``,
``execute_with_lock_retries``) commits its earlier statements before its
version is recorded. If a later step fails, the deploy re-runs the whole
migration, so every step before or between those blocks must tolerate having
already happened.
"""

from __future__ import annotations

from typing import Any

import sqlalchemy as sa
from alembic.operations import Operations


def _inspector(operations: Operations) -> Any:
    return sa.inspect(operations.get_bind())


def create_table_if_missing(operations: Operations, name: str, *columns: Any, **kw: Any) -> None:
    if not _inspector(operations).has_table(name):
        operations.create_table(name, *columns, **kw)


def create_index_if_missing(
    operations: Operations, name: str, table: str, columns: list[str], **kw: Any
) -> None:
    existing = {index["name"] for index in _inspector(operations).get_indexes(table)}
    if name not in existing:
        operations.create_index(name, table, columns, **kw)


def add_column_if_missing(operations: Operations, table: str, column: sa.Column) -> None:
    existing = {c["name"] for c in _inspector(operations).get_columns(table)}
    if column.name not in existing:
        operations.add_column(table, column)


__all__ = ["add_column_if_missing", "create_index_if_missing", "create_table_if_missing"]
