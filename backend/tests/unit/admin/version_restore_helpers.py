from __future__ import annotations

import uuid

from sqlalchemy import text
from sqlmodel import Session

from backend.core.security.sql_safety import build_data_table_name
from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.tests.support.owner_privileges import schema_owner


def make_project(db_session: Session, admin_user: User) -> Project:
    project = Project(id=uuid.uuid4(), name="RestoreP", owner_id=admin_user.id)
    db_session.add(project)
    db_session.commit()
    db_session.refresh(project)
    return project


def make_datatable(db_session: Session, project: Project, suffix: str) -> DataTable:
    pg_name = build_data_table_name(project.id, suffix)
    with schema_owner(db_session):
        db_session.execute(text(f'CREATE TABLE "{pg_name}" (id INTEGER)'))
    db_session.commit()
    datatable = DataTable(
        id=uuid.uuid4(),
        project_id=project.id,
        display_name="Original",
        pg_table_name=pg_name,
        columns=[{"name": "id", "type": "INTEGER"}],
        row_count=0,
        source_filename="orig.csv",
        status="active",
    )
    db_session.add(datatable)
    db_session.commit()
    db_session.refresh(datatable)
    return datatable
