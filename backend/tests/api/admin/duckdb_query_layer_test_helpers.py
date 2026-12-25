"""Shared helpers for DuckDB query layer API tests."""

from __future__ import annotations

import pandas as pd
from sqlmodel import Session

from backend.core.tables.ingestion.core import (
    create_table_from_dataframe,
    sanitize_and_deduplicate_columns,
)
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable


def ingest(session: Session, project: Project, df: pd.DataFrame, name: str) -> DataTable:
    """Run the full ingest path so the DataTable has a live transaction."""
    df.columns = sanitize_and_deduplicate_columns(df.columns.tolist())
    return create_table_from_dataframe(
        session=session,
        project_id=project.id,
        display_name=name,
        df=df,
        source_filename=f"{name}.csv",
    )
