"""Read every row of an uploaded template table, for a copy that keeps its data."""

from __future__ import annotations

import uuid

import pandas as pd
from sqlmodel import Session

from backend.core.middleware.tenant_context import tenant_scope
from backend.core.tables.access.governor import ReadGovernor
from backend.core.tables.duckdb.storage import read_datatable_arrow
from backend.core.tables.ingestion.column_schema import is_internal_column
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable


def template_table_rows(
    session: Session, *, source: Project, table_id: uuid.UUID, columns: list[str]
) -> pd.DataFrame:
    """Every row of an uploaded template table, in the template's declared columns."""
    with tenant_scope(source.tenant_id):
        table = session.get(DataTable, table_id)
        if table is None:
            raise LookupError(f"Template table {table_id} no longer exists.")
        arrow = read_datatable_arrow(
            session,
            table,
            governor=ReadGovernor.for_complete_copy(session, table, inspect_rows=True),
        )
    frame = arrow.to_pandas()
    keep = [name for name in columns if not is_internal_column(name)]
    missing = [name for name in keep if name not in frame.columns]
    if missing:
        raise LookupError(
            f"Template table {table.display_name!r} has no rows for columns {missing}."
        )
    return frame[keep]


__all__ = ["template_table_rows"]
