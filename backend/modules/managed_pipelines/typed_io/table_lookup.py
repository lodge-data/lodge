"""Batch and scope table lookups for pipeline type resolution."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from typing import Optional

from sqlmodel import Session, col, select

from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable


def _get_datatable(session: Session, table_id: uuid.UUID, project: Project) -> Optional[DataTable]:
    row = session.get(DataTable, table_id)
    if row is None or row.project_id != project.id:
        return None
    return row


def _batch_datatables(
    session: Session,
    table_ids: Sequence[uuid.UUID],
    project: Project,
) -> dict[uuid.UUID, DataTable]:
    """Fetch many datatables in one round-trip, filtered to ``project``.

    Used for transform_run nodes whose bound transform references
    multiple datatable inputs. One-at-a-time ``session.get()`` would
    issue N SELECTs per node; batching keeps the graph endpoint at
    O(distinct-datatable-count) overall rather than O(per-input).
    """
    if not table_ids:
        return {}
    unique_ids = list({tid for tid in table_ids if tid is not None})
    statement = select(DataTable).where(col(DataTable.id).in_(unique_ids))
    rows = session.scalars(statement).all()
    return {row.id: row for row in rows if row.project_id == project.id}
