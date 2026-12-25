"""Shared helpers for transform filter-spec API tests."""

from __future__ import annotations

import uuid

from sqlalchemy import text
from sqlmodel import Session

from backend.core.security.sql_safety import build_data_table_name
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.tests.support.owner_privileges import schema_owner


def seed_datatable(
    db_session: Session,
    project: Project,
    *,
    name: str = "people",
    columns: list[dict] | None = None,
    rows: list[dict] | None = None,
) -> DataTable:
    """Seed a real Postgres table + DataTable row matching the
    filter-spec compiler's expectations."""
    pg_name = build_data_table_name(project.id, name)
    cols = columns or [
        {"name": "id", "type": "INTEGER"},
        {"name": "name", "type": "TEXT"},
        {"name": "age", "type": "INTEGER"},
    ]
    col_ddl = ", ".join(f'"{c["name"]}" {c["type"]}' for c in cols)
    with schema_owner(db_session):
        db_session.execute(text(f'CREATE TABLE "{pg_name}" ({col_ddl})'))
    if rows:
        col_names = ", ".join(f'"{c["name"]}"' for c in cols)
        placeholders = ", ".join(f":{c['name']}" for c in cols)
        for r in rows:
            db_session.execute(
                text(f'INSERT INTO "{pg_name}" ({col_names}) VALUES ({placeholders})'),
                r,
            )
    dt = DataTable(
        id=uuid.uuid4(),
        project_id=project.id,
        display_name=name,
        pg_table_name=pg_name,
        columns=cols,
        row_count=len(rows or []),
        source_filename=f"{name}.csv",
    )
    db_session.add(dt)
    db_session.commit()
    db_session.refresh(dt)
    return dt
