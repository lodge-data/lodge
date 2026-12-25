"""Explain a SQL transform failure caused by an input column that went away.

DuckDB reports only that a column is missing. When the column existed in an
earlier version of an input table, the useful answer is when that input
changed and what now sits in the column's place, so the person fixing the
transform can tell a source edit (a renamed spreadsheet header) from a typo.
"""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Iterable
from datetime import datetime

from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_visibility import same_scope_sql
from backend.core.tables.row_origin import user_columns
from backend.models.tables.data_tables import DataTable
from backend.models.tables.transactions import DataTableTransaction

_MISSING_COLUMN_PATTERNS = (
    re.compile(r'Referenced column "([^"]+)" not found'),
    re.compile(r'does not have a column named "([^"]+)"'),
)


def missing_column_name(error_text: str) -> str | None:
    """The column a DuckDB binder error says is missing, or None."""
    for pattern in _MISSING_COLUMN_PATTERNS:
        match = pattern.search(error_text)
        if match:
            return match.group(1)
    return None


# Bounds the walk the same way table change history does; a longer history
# stops being explained rather than scanned.
_MAX_HISTORY = 10_000
_IN_SCOPE = same_scope_sql("t.project_branch_id", ":branch", left_table="data_table_transactions")

# Walks parent links back from the live transaction, carrying only ids and
# times, and stops at the first commit whose schema had the column.
_LAST_COMMIT_WITH_COLUMN = text(
    f"""
    WITH RECURSIVE chain AS (
        SELECT t.id, t.parent_transaction_id, t.created_at,
               CAST(NULL AS timestamptz) AS replaced_at,
               t.schema_snapshot @> CAST(:probe AS jsonb) AS hit, 0 AS depth
        FROM data_table_transactions t
        WHERE t.id = :head AND t.datatable_id = :table
          AND t.tenant_id IS NOT DISTINCT FROM :tenant AND {_IN_SCOPE}
        UNION ALL
        SELECT t.id, t.parent_transaction_id, t.created_at, chain.created_at,
               t.schema_snapshot @> CAST(:probe AS jsonb), chain.depth + 1
        FROM data_table_transactions t JOIN chain ON t.id = chain.parent_transaction_id
        WHERE NOT chain.hit AND chain.depth < :maximum AND t.datatable_id = :table
          AND t.tenant_id IS NOT DISTINCT FROM :tenant AND {_IN_SCOPE}
    )
    SELECT id, replaced_at FROM chain WHERE hit
    """
)


def _last_schema_with(
    session: Session, table: DataTable, column: str
) -> tuple[list[str], datetime | None] | None:
    """The newest live-history schema of ``table`` with ``column``, and when it was replaced."""
    if table.live_transaction_id is None:
        return None
    row = session.execute(
        _LAST_COMMIT_WITH_COLUMN,
        {
            "head": table.live_transaction_id,
            "table": table.id,
            "tenant": table.tenant_id,
            "branch": table.project_branch_id,
            "probe": json.dumps([{"name": column}]),
            "maximum": _MAX_HISTORY,
        },
    ).first()
    if row is None:
        return None
    holder = session.get(DataTableTransaction, row.id)
    if holder is None:
        return None
    return user_columns(table, holder), row.replaced_at


def explain_missing_column(
    session: Session, error_text: str, inputs: Iterable[tuple[str, DataTable]]
) -> str | None:
    """Say which input lost the column the SQL names, when, and what replaced it.

    ``inputs`` pairs each SQL name with the table it reads. Returns None when
    the error is not a missing column or no input ever had that column, so the
    caller keeps DuckDB's own message for a plain typo.
    """
    column = missing_column_name(error_text)
    if column is None:
        return None
    checked: set[uuid.UUID] = set()
    for alias, table in inputs:
        current = user_columns(table)
        if table.id in checked or column in current:
            continue
        checked.add(table.id)
        previous = _last_schema_with(session, table, column)
        if previous is None:
            continue
        before, replaced_at = previous
        when = f" on {replaced_at:%Y-%m-%d %H:%M} UTC" if replaced_at else ""
        subject = f'Input "{alias}" ({table.display_name}) no longer has column "{column}"'
        position = before.index(column)
        successor = current[position] if position < len(current) else None
        if successor is not None and successor not in before:
            return (
                f"{subject}: its source renamed column {position + 1} to "
                f'"{successor}"{when}. Update the transform to read "{successor}", '
                "or restore the original header in the source."
            )
        return (
            f"{subject}: the column was removed from its source{when}. "
            "Update the transform, or restore the column in the source."
        )
    return None
