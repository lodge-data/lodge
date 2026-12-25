"""Render migration column predicates from the canonical public-reader names."""

from backend.core.tables.ingestion.column_schema import INTERNAL_COLUMN_NAMES


def render_internal_table_columns(source: str) -> str:
    """Assert the expected predicate and quote only the repository-owned names."""
    token = "%INTERNAL_TABLE_COLUMNS%"
    if source.count(token) != 1:
        raise RuntimeError("Table column predicate template changed")
    names = ",".join("'" + name.replace("'", "''") + "'" for name in sorted(INTERNAL_COLUMN_NAMES))
    return source.replace(token, names)
