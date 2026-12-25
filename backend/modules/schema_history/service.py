"""Schema-snapshot read/write helpers.

:func:`record_schema_snapshot_if_changed` is the intended write hook
for caller-side use — it compares the incoming columns to the latest
stored snapshot and only inserts when the two differ. Callers that
always want to snapshot (e.g. an explicit "capture now" button) use
the raw :func:`record_schema_snapshot`.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from sqlmodel import Session, col, select

from backend.models.tables.schema_snapshots import DataTableSchemaSnapshot


def _normalized(columns: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Normalize a column list for stable comparison.

    Order matters for users (they see it), so we don't re-sort the
    columns themselves. We just drop keys beyond ``name``/``type``
    since downstream producers sometimes stash transient fields
    (ids, UI state) that shouldn't trigger a drift.
    """
    out: list[dict[str, Any]] = []
    for c in columns or []:
        if not isinstance(c, dict):
            continue
        entry = {"name": c.get("name"), "type": c.get("type")}
        out.append(entry)
    return out


def columns_equal(a: list[dict[str, Any]] | None, b: list[dict[str, Any]] | None) -> bool:
    """True when two column lists are schema-equivalent."""
    return _normalized(a or []) == _normalized(b or [])


def record_schema_snapshot(
    session: Session,
    *,
    datatable_id: uuid.UUID,
    columns: list[dict[str, Any]],
    tenant_id: Optional[uuid.UUID] = None,
    captured_at: Optional[datetime] = None,
) -> DataTableSchemaSnapshot:
    """Append one snapshot unconditionally. ``columns`` is normalized
    to ``name``/``type`` pairs before storage."""
    snap = DataTableSchemaSnapshot(
        tenant_id=tenant_id,
        datatable_id=datatable_id,
        schema_snapshot=_normalized(columns),
        captured_at=captured_at or datetime.now(timezone.utc),
    )
    session.add(snap)
    session.flush()
    return snap


def record_schema_snapshot_if_changed(
    session: Session,
    *,
    datatable_id: uuid.UUID,
    columns: list[dict[str, Any]],
    tenant_id: Optional[uuid.UUID] = None,
    captured_at: Optional[datetime] = None,
) -> Optional[DataTableSchemaSnapshot]:
    """Append only when the incoming columns differ from the latest
    stored snapshot. Returns ``None`` when no row landed (the shape
    matched the previous snapshot).

    The first snapshot for a new datatable always lands, so the
    history view has a zero-point reference even if the table never
    changes again.
    """
    latest = latest_snapshot(session, datatable_id=datatable_id, tenant_id=tenant_id)
    if latest is not None and columns_equal(latest.schema_snapshot, columns):
        return None
    return record_schema_snapshot(
        session,
        datatable_id=datatable_id,
        columns=columns,
        tenant_id=tenant_id,
        captured_at=captured_at,
    )


def latest_snapshot(
    session: Session,
    *,
    datatable_id: uuid.UUID,
    tenant_id: Optional[uuid.UUID] = None,
) -> Optional[DataTableSchemaSnapshot]:
    """Most recent snapshot for one datatable, or ``None``."""
    stmt = (
        select(DataTableSchemaSnapshot)
        .where(col(DataTableSchemaSnapshot.datatable_id) == datatable_id)
        .order_by(col(DataTableSchemaSnapshot.captured_at).desc())
        .limit(1)
    )
    if tenant_id is None:
        stmt = stmt.where(col(DataTableSchemaSnapshot.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(DataTableSchemaSnapshot.tenant_id) == tenant_id)
    return session.scalars(stmt).one_or_none()


def snapshots_for_datatable(
    session: Session,
    *,
    datatable_id: uuid.UUID,
    tenant_id: Optional[uuid.UUID] = None,
    limit: Optional[int] = 100,
) -> list[DataTableSchemaSnapshot]:
    """Full history newest-first. ``limit=None`` for all rows."""
    stmt = (
        select(DataTableSchemaSnapshot)
        .where(col(DataTableSchemaSnapshot.datatable_id) == datatable_id)
        .order_by(col(DataTableSchemaSnapshot.captured_at).desc())
    )
    if tenant_id is None:
        stmt = stmt.where(col(DataTableSchemaSnapshot.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(DataTableSchemaSnapshot.tenant_id) == tenant_id)
    if limit is not None:
        stmt = stmt.limit(limit)
    return list(session.scalars(stmt).all())
