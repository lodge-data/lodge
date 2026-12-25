"""Tests for the Python transform executor.

Pins:

- Happy path: source defines ``def transform(inputs)`` returning
  a DataFrame; result lands as a new DataTable with the right
  columns + row count + the transform's output_asset stamp.
- Re-run: same transform run twice updates the existing
  DataTable in place (preserves output_asset_id for lineage).
- Rename: changing display_name drops the old underlying pg
  table.
- Input resolution rejects: missing ``name``, non-identifier
  name, duplicate name, missing id, cross-project id, non-
  datatable kind, tampered upstream pg_table_name.
- Runner exit codes (caller-facing message scrubbing):
  - 2: source missing ``transform`` callable
  - 3: ``transform()`` returned non-DataFrame
  - 4: source raised at compile / call
  - timeout: wall-clock kill maps to TIMEOUT message
"""

# ruff: noqa: F401

from __future__ import annotations

import textwrap
import uuid
from datetime import datetime, timezone

import pytest
from pandas import DataFrame
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlmodel import Session, select

from backend.core.security.sql_safety import PG_IDENT_RE, build_data_table_name
from backend.core.transforms.execution.python import (
    PythonExecutionError,
    execute_python_transform,
)
from backend.core.transforms.runners.python import _effective_proc_cap
from backend.models.projects.projects import Project
from backend.models.tables.branches import DataTableBranch
from backend.models.tables.data_tables import DataTable
from backend.models.tables.transactions import (
    TRANSACTION_TYPE_SNAPSHOT,
    DataTableTransaction,
)
from backend.models.transforms import Transform
from backend.tests.support.owner_privileges import schema_owner

pytestmark = pytest.mark.unit


def _make_pg_table(session: Session, pg_name: str, rows: list[dict]) -> None:
    assert PG_IDENT_RE.fullmatch(pg_name)
    with schema_owner(session):
        session.execute(text(f'CREATE TABLE "{pg_name}" (id INTEGER, label TEXT)'))
    for r in rows:
        session.execute(
            text(f'INSERT INTO "{pg_name}" (id, label) VALUES (:id, :label)'),
            r,
        )
    session.commit()


def _seed_input(
    session: Session,
    project: Project,
    *,
    suffix: str,
    rows: list[dict],
    display_name: str = "upstream",
) -> DataTable:
    pg_name = build_data_table_name(project.id, suffix)
    _make_pg_table(session, pg_name, rows)
    columns = [{"name": "id", "type": "INTEGER"}, {"name": "label", "type": "TEXT"}]
    dt = DataTable(
        id=uuid.uuid4(),
        project_id=project.id,
        tenant_id=project.tenant_id,
        display_name=display_name,
        pg_table_name=pg_name,
        columns=columns,
        row_count=len(rows),
        source_filename="upstream.csv",
    )
    session.add(dt)
    session.commit()
    session.refresh(dt)
    # Commit a real snapshot transaction + data file so the engine-aware read
    # seam (read_datatable_arrow) can serve the input. The raw pg table above is
    # kept for tests that assert on the legacy Postgres projection.
    from backend.core.tables.transactions import commit_snapshot

    commit_snapshot(
        session,
        datatable_id=dt.id,
        df=DataFrame(rows),
        schema_snapshot=columns,
        idempotency_key=f"seed-{suffix}",
    )
    session.commit()
    session.refresh(dt)
    return dt


def _seed_transform(
    session: Session,
    project: Project,
    *,
    display_name: str,
    source_code: str,
    inputs: list[dict] | None = None,
    kind: str = "python",
) -> Transform:
    t = Transform(
        id=uuid.uuid4(),
        project_id=project.id,
        tenant_id=project.tenant_id,
        display_name=display_name,
        kind=kind,
        source_code=source_code,
        inputs=inputs or [],
    )
    session.add(t)
    session.commit()
    session.refresh(t)
    return t


# Tighter timeouts in tests so a stuck case fails fast rather
# than hanging the whole suite.
_FAST_KW = {
    "timeout_seconds": 30,
    "memory_mb": 512,
    "cpu_seconds": 20,
    "file_mb": 64,
    "proc_cap": 32,
}

__all__ = [name for name in globals() if not name.startswith("__")]
