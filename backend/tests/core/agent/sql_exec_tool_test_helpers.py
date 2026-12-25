from __future__ import annotations

import uuid

import pandas as pd
import pytest
from sqlmodel import Session

from backend.core.agent.sql_exec.tool import ExecProjectSqlTool
from backend.core.tables.ingestion.core import create_table_from_dataframe
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable


@pytest.fixture
def sales_table(db_session: Session, project: Project) -> DataTable:
    df = pd.DataFrame(
        {
            "id": [1, 2, 3, 4],
            "product": ["widget", "gadget", "widget", "sprocket"],
            "amount": [10.0, 25.5, 7.25, 99.0],
        }
    )
    return create_table_from_dataframe(
        db_session,
        project.id,
        "Sales",
        df,
        source_filename="sales.csv",
    )


@pytest.fixture
def people_table(db_session: Session, project: Project) -> DataTable:
    df = pd.DataFrame(
        {
            "id": [1, 2],
            "name": ["Alice", "Bob"],
        }
    )
    return create_table_from_dataframe(
        db_session,
        project.id,
        "People",
        df,
        source_filename="people.csv",
    )


@pytest.fixture
def other_project_table(db_session: Session, admin_user) -> DataTable:
    """A DataTable belonging to a different project than ``project``."""
    other_project = Project(
        id=uuid.uuid4(),
        name="Other Project",
        owner_id=admin_user.id,
    )
    db_session.add(other_project)
    db_session.commit()
    df = pd.DataFrame({"secret": ["s1", "s2"]})
    return create_table_from_dataframe(
        db_session,
        other_project.id,
        "Secrets",
        df,
        source_filename="secrets.csv",
    )


def make_tool(
    session_factory,
    project: Project,
    *tables: DataTable,
) -> ExecProjectSqlTool:
    meta = [
        {
            "pg_table_name": t.pg_table_name,
            "display_name": t.display_name,
            "columns": t.columns,
            "row_count": t.row_count,
        }
        for t in tables
    ]
    return ExecProjectSqlTool(session_factory, project.id, meta, user_id=project.owner_id)
