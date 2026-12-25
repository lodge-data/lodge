"""Shared helpers for SQL executor unit tests."""

from __future__ import annotations

import uuid

from sqlalchemy import text
from sqlmodel import Session

from backend.core.db.owner_operations import create_asset_table
from backend.core.security.sql_safety import PG_IDENT_RE, build_data_table_name
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.transforms import Transform


def project_pg_name(project: Project, suffix: str) -> str:
    """Build a pg_table_name in this project's data namespace so
    the cross-project guard accepts it."""
    return build_data_table_name(project.id, suffix)


def make_pg_table(session: Session, pg_name: str, rows: list[dict]) -> None:
    assert PG_IDENT_RE.fullmatch(pg_name)
    create_asset_table(session, pg_name, [("id", "INTEGER"), ("label", "TEXT")])
    for r in rows:
        session.execute(
            text(f'INSERT INTO "{pg_name}" (id, label) VALUES (:id, :label)'),
            r,
        )
    session.commit()


def seed_input_datatable(
    session: Session,
    project: Project,
    *,
    pg_name: str,
    rows: list[dict],
) -> DataTable:
    make_pg_table(session, pg_name, rows)
    dt = DataTable(
        id=uuid.uuid4(),
        project_id=project.id,
        display_name="upstream",
        pg_table_name=pg_name,
        columns=[{"name": "id", "type": "INTEGER"}, {"name": "label", "type": "TEXT"}],
        row_count=len(rows),
        source_filename="upstream.csv",
    )
    session.add(dt)
    session.commit()
    session.refresh(dt)
    return dt


def seed_transform(
    session: Session,
    project: Project,
    *,
    display_name: str,
    source_code: str,
    inputs: list[dict] | None = None,
    kind: str = "sql",
) -> Transform:
    t = Transform(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name=display_name,
        kind=kind,
        source_code=source_code,
        inputs=inputs or [],
    )
    session.add(t)
    session.commit()
    session.refresh(t)
    return t
