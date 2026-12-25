"""Shared fixtures for transform API tests."""

from __future__ import annotations

import pandas as pd
from sqlmodel import Session

from backend.core.tables.ingestion.core import create_table_from_dataframe
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable


def seed_input_datatable(
    db_session: Session,
    project: Project,
    *,
    pg_name: str,
    rows: list[dict],
) -> DataTable:
    return create_table_from_dataframe(
        session=db_session,
        project_id=project.id,
        display_name=pg_name,
        df=pd.DataFrame(rows),
        source_filename="upstream.csv",
    )
