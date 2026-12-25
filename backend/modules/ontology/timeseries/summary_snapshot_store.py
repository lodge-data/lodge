"""Postgres copy of a shape's last-complete projection (the durable serving state).

Redis is the hot copy; this table is what a read falls back to when Redis has
nothing, including when a payload exceeds Redis's entry limit. Every function
takes the caller's session and never opens its own: a read already holds a pooled connection, and
a nested checkout from the same pool is the failure mode that took the API down
on 2026-09-26. Reads and publishes run through the ORM so the exact-branch
scope and the tenant row-level-security policies apply as they do to any table.
"""

from __future__ import annotations

import hashlib
import json
import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Literal

from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, col

from backend.core.ontology.branch_scope import current_project_branch_id
from backend.models.summary_projection_snapshots import SummaryProjectionSnapshot

logger = logging.getLogger(__name__)

Payload = Literal["index", "summaries"]


def summary_shape_id(stable_prefix: str, branch_id: uuid.UUID | None) -> str:
    """Stable identity of a shape within a branch."""
    return hashlib.sha256(
        json.dumps(
            {
                "stable_prefix": stable_prefix,
                "branch_id": str(branch_id) if branch_id is not None else None,
            },
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
    ).hexdigest()


def snapshot_shape_id(context: Any) -> str | None:
    if context.stable_prefix is None or context.project_id is None:
        return None
    return summary_shape_id(context.stable_prefix, current_project_branch_id())


@dataclass(frozen=True)
class StoredSnapshot:
    revision: str
    cache_prefix: str
    payload: bytes


def publish(
    session: Session,
    *,
    shape_id: str,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    revision: str,
    cache_prefix: str,
    index_payload: bytes | None,
    summaries_payload: bytes | None,
) -> None:
    """Replace the shape's snapshot with this revision, atomically, and commit.

    A single row per shape means the superseded revision is removed by the same
    statement that writes the new one. Two publishers racing on a first insert
    collide on the unique ``shape_id``; the loser retries as an update.
    """

    size = len(index_payload or b"") + len(summaries_payload or b"")
    for attempt in range(2):
        row = session.execute(
            select(SummaryProjectionSnapshot).where(
                col(SummaryProjectionSnapshot.shape_id) == shape_id
            )
        ).scalar_one_or_none()
        if row is None:
            row = SummaryProjectionSnapshot(
                shape_id=shape_id, project_id=project_id, tenant_id=tenant_id
            )
        row.revision = revision
        row.cache_prefix = cache_prefix
        row.index_payload = index_payload
        row.summaries_payload = summaries_payload
        row.payload_bytes = size
        row.updated_at = datetime.now(timezone.utc)
        session.add(row)
        try:
            session.commit()
            return
        except IntegrityError:
            session.rollback()
            if attempt:
                raise


def load(session: Session, shape_id: str, payload: Payload) -> StoredSnapshot | None:
    """The shape's snapshot with only the requested payload column fetched."""

    column = (
        col(SummaryProjectionSnapshot.index_payload)
        if payload == "index"
        else col(SummaryProjectionSnapshot.summaries_payload)
    )
    row = session.execute(
        select(
            col(SummaryProjectionSnapshot.revision),
            col(SummaryProjectionSnapshot.cache_prefix),
            column,
        ).where(col(SummaryProjectionSnapshot.shape_id) == shape_id)
    ).first()
    if row is None or row[2] is None:
        return None
    return StoredSnapshot(revision=row[0], cache_prefix=row[1], payload=bytes(row[2]))


def revision_of(session: Session, shape_id: str) -> str | None:
    """Return a revision only when both durable payloads are present."""
    return session.execute(
        select(col(SummaryProjectionSnapshot.revision)).where(
            col(SummaryProjectionSnapshot.shape_id) == shape_id,
            col(SummaryProjectionSnapshot.index_payload).is_not(None),
            col(SummaryProjectionSnapshot.summaries_payload).is_not(None),
        )
    ).scalar_one_or_none()


# Snapshots are a serving cache keyed by shape id; the shape id already names
# its branch. Collection must work for a branch that has since merged into Main
# (the ORM branch guard rightly refuses data writes "into" a merged branch, and
# that refusal used to abort the whole refresh sweep on production). So the
# collector deletes by exact shape id, unscoped, as the system: the predicate is
# the boundary, and nothing here reads or writes project data.
_DELETE_SHAPES = text("DELETE FROM summary_projection_snapshots WHERE shape_id = ANY(:shape_ids)")
# The per-value slices of a snapshot (summary_partition_store) live and die with it.
_DELETE_SHAPE_PARTITIONS = text(
    "DELETE FROM summary_projection_partitions WHERE shape_id = ANY(:shape_ids)"
)


def delete_shape(session: Session, shape_id: str) -> None:
    session.execute(_DELETE_SHAPES, {"shape_ids": [shape_id]})
    session.execute(_DELETE_SHAPE_PARTITIONS, {"shape_ids": [shape_id]})
    session.commit()


def delete_orphans(session: Session, registered_shape_ids: set[str], idle_days: int) -> int:
    """Delete snapshots no registry entry names and nothing has published for a while.

    A shape the registry still lists is kept whatever its age. Callers must pass
    the registry's full membership, and must not call this when it could not be
    read, or every old snapshot would look orphaned.
    """

    cutoff = datetime.now(timezone.utc) - timedelta(days=idle_days)
    # The scheduler sweeps with no branch scope, and a scoped read would see
    # only Main's snapshots and never collect an abandoned branch's.
    stale = (
        select(
            col(SummaryProjectionSnapshot.shape_id),
            col(SummaryProjectionSnapshot.project_branch_id),
        )
        .where(col(SummaryProjectionSnapshot.updated_at) < cutoff)
        .execution_options(include_all_project_branches=True)
    )
    doomed: dict[uuid.UUID | None, list[str]] = {}
    for shape_id, branch_id in session.execute(stale).all():
        if shape_id not in registered_shape_ids:
            doomed.setdefault(branch_id, []).append(shape_id)
    shape_ids = [shape_id for ids in doomed.values() for shape_id in ids]
    if shape_ids:
        session.execute(_DELETE_SHAPES, {"shape_ids": shape_ids})
        session.execute(_DELETE_SHAPE_PARTITIONS, {"shape_ids": shape_ids})
    session.commit()
    return sum(len(ids) for ids in doomed.values())


def count(session: Session) -> int:
    return int(
        session.execute(select(func.count()).select_from(SummaryProjectionSnapshot)).scalar_one()
    )


__all__ = [
    "Payload",
    "StoredSnapshot",
    "count",
    "delete_orphans",
    "delete_shape",
    "load",
    "publish",
    "revision_of",
    "snapshot_shape_id",
    "summary_shape_id",
]
