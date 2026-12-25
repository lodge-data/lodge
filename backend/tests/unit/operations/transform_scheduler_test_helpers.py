"""Shared helpers for transform scheduler unit tests."""

from __future__ import annotations

import uuid

from sqlalchemy import text
from sqlmodel import Session

from backend.core.security.sql_safety import build_data_table_name
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.transforms import Transform
from backend.tests.support.owner_privileges import schema_owner


def seed_input(
    session: Session,
    project: Project,
    *,
    suffix: str,
    rows: list[dict],
) -> DataTable:
    pg_name = build_data_table_name(project.id, suffix)
    with schema_owner(session):
        session.execute(text(f'CREATE TABLE "{pg_name}" (id INTEGER, label TEXT)'))
    for row in rows:
        session.execute(
            text(f'INSERT INTO "{pg_name}" (id, label) VALUES (:id, :label)'),
            row,
        )
    table = DataTable(
        id=uuid.uuid4(),
        project_id=project.id,
        display_name=suffix,
        pg_table_name=pg_name,
        columns=[{"name": "id", "type": "INTEGER"}, {"name": "label", "type": "TEXT"}],
        row_count=len(rows),
        source_filename="up.csv",
    )
    session.add(table)
    session.commit()
    session.refresh(table)
    return table


def seed_transform(
    session: Session,
    project: Project,
    **kwargs,
) -> Transform:
    transform = Transform(
        id=uuid.uuid4(),
        project_id=project.id,
        kind=kwargs.pop("kind", "sql"),
        created_by=kwargs.pop("created_by", project.owner_id),
        **kwargs,
    )
    session.add(transform)
    session.commit()
    session.refresh(transform)
    return transform
