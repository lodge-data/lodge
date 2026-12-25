"""The audit record of every source write-back attempt, kept whatever the edit's fate.

Rows are written in their own short transaction. A refused edit rolls back
the Lodge transaction it belonged to, and the record of why it was refused,
with both values, must survive that rollback; a written source cell must stay
recorded even if Lodge later fails to commit its own side.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import and_
from sqlmodel import Session, col, select

from backend.core.db.session import get_session
from backend.core.ontology.branch_scope import exact_branch_scope_clause, selected_branch_scope
from backend.models.base import utcnow
from backend.models.tables.source_writebacks import (
    OPEN_STATUSES,
    STATUS_NOT_WRITTEN,
    STATUS_QUEUED,
    SourceWriteback,
)
from backend.modules.ontology.source_writeback.cells import SourceCell


@dataclass(frozen=True)
class Attempt:
    """Who made the edit, where, and why: shared by every row one edit writes."""

    project_id: uuid.UUID
    tenant_id: uuid.UUID | None
    project_branch_id: uuid.UUID | None
    entity_id: uuid.UUID
    property_name: str
    mapping_id: uuid.UUID
    operation_run_id: uuid.UUID | None
    actor_id: uuid.UUID | None
    #: No person triggered the edit: later writes of it run unattended.
    background: bool = False


def _json(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool, list, dict)):
        return value
    return str(value)


def _actor(value: uuid.UUID | str | None) -> uuid.UUID | None:
    if value is None:
        return None
    try:
        return uuid.UUID(str(value))
    except ValueError:
        return None


def record(
    attempt: Attempt,
    *,
    status: str,
    reason: str | None,
    lodge_value: Any,
    cell: SourceCell | None = None,
    connector_type: str | None = None,
    location: str | None = None,
    source_value: Any = None,
    source_current_value: Any = None,
    session: Session | None = None,
) -> uuid.UUID:
    """Append one attempt; in ``session`` when given, else in its own committed transaction.

    A caller whose transaction may roll back (an edit that can be refused)
    passes no session. Materialization passes its own: it holds locks a
    second connection's foreign-key checks would wait on.
    """
    row = SourceWriteback(
        tenant_id=attempt.tenant_id,
        project_id=attempt.project_id,
        project_branch_id=attempt.project_branch_id,
        mapping_id=attempt.mapping_id,
        entity_id=attempt.entity_id,
        property_name=attempt.property_name,
        source_datatable_id=cell.table.id if cell is not None else None,
        source_row_id=(cell.row_id or None) if cell is not None else None,
        source_column=cell.column if cell is not None else None,
        connector_id=cell.table.connector_config_id if cell is not None else None,
        connector_type=connector_type,
        location=location,
        read_value=_json(cell.read_value) if cell is not None else None,
        lodge_value=_json(lodge_value),
        source_value=_json(source_value),
        source_current_value=_json(source_current_value),
        status=status,
        reason=reason,
        operation_run_id=attempt.operation_run_id,
        background=attempt.background,
        actor_id=_actor(attempt.actor_id),
    )
    if session is not None:
        session.add(row)
        session.flush()
        return row.id
    with get_session() as own:
        own.add(row)
        own.commit()
        return row.id


def resolve_open(
    session: Session,
    *,
    project_id: uuid.UUID,
    mapping_id: uuid.UUID,
    entity_id: uuid.UUID,
    property_name: str,
    resolved_by: uuid.UUID | str | None,
) -> None:
    """Resolve only this mapping's pending edits in the transaction that owns the retry."""
    rows = session.exec(
        select(SourceWriteback).where(
            SourceWriteback.project_id == project_id,
            exact_branch_scope_clause(SourceWriteback),
            SourceWriteback.mapping_id == mapping_id,
            SourceWriteback.entity_id == entity_id,
            SourceWriteback.property_name == property_name,
            col(SourceWriteback.status).in_(OPEN_STATUSES),
            col(SourceWriteback.resolved_at).is_(None),
        )
    )
    now = utcnow()
    for row in rows:
        row.resolved_at = now
        row.resolved_by = _actor(resolved_by)


def queued_clause() -> Any:
    """Open queued edits in the current scope: kept in Lodge until their source takes them."""
    return and_(
        col(SourceWriteback.status) == STATUS_QUEUED,
        col(SourceWriteback.resolved_at).is_(None),
        exact_branch_scope_clause(SourceWriteback),
    )


def waiting_places(session: Session, entity_ids: list[uuid.UUID]) -> dict[str, list[str | None]]:
    """Where each property's queued edits will be written, for the records ``entity_ids``.

    ``None`` is an edit whose cell is not known yet: its column is still to be
    picked. The record shows each as saved and on its way.
    """
    if not entity_ids:
        return {}
    rows = session.exec(
        select(SourceWriteback.property_name, SourceWriteback.location).where(
            col(SourceWriteback.entity_id).in_(entity_ids), queued_clause()
        )
    ).all()
    places: dict[str, set[str | None]] = {}
    for name, location in rows:
        places.setdefault(name, set()).add(location)
    return {name: sorted(found, key=lambda place: place or "") for name, found in places.items()}


def branch_pending_writebacks(
    session: Session,
    *,
    project_id: uuid.UUID,
    branch_id: uuid.UUID,
    entity_ids: list[uuid.UUID],
) -> dict[uuid.UUID, list[SourceWriteback]]:
    """Latest open branch-deferred source write-back per entity/property/mapping/cell."""
    if not entity_ids:
        return {}
    with selected_branch_scope(branch_id):
        rows = session.exec(
            select(SourceWriteback)
            .where(
                SourceWriteback.project_id == project_id,
                exact_branch_scope_clause(SourceWriteback),
                SourceWriteback.status == STATUS_NOT_WRITTEN,
                col(SourceWriteback.resolved_at).is_(None),
                col(SourceWriteback.entity_id).in_(entity_ids),
            )
            .order_by(col(SourceWriteback.created_at).desc(), col(SourceWriteback.id).desc())
        ).all()
    by_entity: dict[uuid.UUID, list[SourceWriteback]] = {}
    seen: set[tuple[uuid.UUID, str, uuid.UUID | None, str | None]] = set()
    for row in rows:
        if row.entity_id is None:
            continue
        key = (row.entity_id, row.property_name, row.mapping_id, row.location)
        if key in seen:
            continue
        seen.add(key)
        by_entity.setdefault(row.entity_id, []).append(row)
    return by_entity


def source_urls_for_writebacks(
    session: Session, rows: list[SourceWriteback]
) -> dict[uuid.UUID, str]:
    """Direct external source URL per write-back row when derivable from its synced table."""
    from backend.models.tables.data_tables import DataTable
    from backend.modules.ontology.source_writeback.address_sheets import sheet_cell_url

    dt_ids = sorted(
        {
            row.source_datatable_id
            for row in rows
            if row.connector_type == "google_drive" and row.source_datatable_id is not None
        },
        key=str,
    )
    if not dt_ids:
        return {}
    paths = dict(
        session.exec(
            select(col(DataTable.id), col(DataTable.source_path))
            .where(col(DataTable.id).in_(dt_ids))
            .execution_options(include_all_project_branches=True)
        ).all()
    )
    urls: dict[uuid.UUID, str] = {}
    for row in rows:
        if row.connector_type != "google_drive" or row.source_datatable_id is None:
            continue
        source_path = paths.get(row.source_datatable_id) or ""
        file_id, _, suffix = str(source_path).partition("#sheet=")
        if suffix and file_id:
            urls[row.id] = sheet_cell_url(file_id)
    return urls


__all__ = [
    "Attempt",
    "branch_pending_writebacks",
    "queued_clause",
    "record",
    "resolve_open",
    "source_urls_for_writebacks",
    "waiting_places",
]
