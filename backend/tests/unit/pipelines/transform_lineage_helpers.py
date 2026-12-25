from __future__ import annotations

import uuid

from pandas import DataFrame
from sqlalchemy import text
from sqlmodel import Session, col, select

from backend.core.security.sql_safety import build_data_table_name
from backend.core.tables.transactions import commit_snapshot
from backend.models.assets.edges import AssetEdge
from backend.models.assets.materializations import AssetMaterialization
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.transforms import Transform
from backend.tests.support.owner_privileges import schema_owner

FAST_PYTHON_EXECUTOR_KW = {
    "timeout_seconds": 30,
    "memory_mb": 512,
    "cpu_seconds": 20,
    "file_mb": 64,
    "proc_cap": 32,
}


def make_pg_table(session: Session, pg_name: str, rows: list[dict]) -> None:
    with schema_owner(session):
        session.execute(text(f'CREATE TABLE "{pg_name}" (id INTEGER, label TEXT)'))
    for row in rows:
        session.execute(
            text(f'INSERT INTO "{pg_name}" (id, label) VALUES (:id, :label)'),
            row,
        )
    session.commit()


def seed_input(
    session: Session,
    project: Project,
    *,
    suffix: str,
    rows: list[dict],
) -> DataTable:
    pg_name = build_data_table_name(project.id, suffix)
    make_pg_table(session, pg_name, rows)
    datatable = DataTable(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name=suffix,
        pg_table_name=pg_name,
        columns=[
            {"name": "id", "type": "INTEGER"},
            {"name": "label", "type": "TEXT"},
        ],
        row_count=len(rows),
        source_filename="up.csv",
    )
    session.add(datatable)
    session.commit()
    session.refresh(datatable)
    if rows:
        commit_snapshot(
            session,
            datatable_id=datatable.id,
            df=DataFrame(rows),
            schema_snapshot=datatable.columns,
            idempotency_key=f"seed-{suffix}",
        )
        session.commit()
        session.refresh(datatable)
    return datatable


def seed_transform(
    session: Session,
    project: Project,
    **kwargs,
) -> Transform:
    transform = Transform(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        **kwargs,
    )
    session.add(transform)
    session.commit()
    session.refresh(transform)
    return transform


def edges_into(session: Session, downstream_id: uuid.UUID) -> list[AssetEdge]:
    return list(
        session.scalars(select(AssetEdge).where(col(AssetEdge.downstream_id) == downstream_id))
    )


def materializations_for(
    session: Session,
    asset_id: uuid.UUID,
) -> list[AssetMaterialization]:
    return list(
        session.scalars(
            select(AssetMaterialization).where(col(AssetMaterialization.asset_id) == asset_id)
        )
    )
