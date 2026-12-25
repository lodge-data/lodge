"""A run never attaches a new link to another project's record that was removed.

A mapping may name targets in another project of the tenant. The owner can
archive one of them while a long run is in flight, after the run resolved its
targets. The edge stamp trigger refuses a new edge to an archived foreign
endpoint, which would fail the whole batch. Before a row creates such an edge,
the run checks the target once per batch transaction, under a share lock that
holds until the batch commits, and records the reference as an unresolved
target instead, with the same value-free reason as a target that was never
there (``foreign_target_access``), so the run does not reveal the deletion. A
link that already exists is kept: it resolves to the deleted record and its
reason (rule 6).

Same-project targets cost one attribute comparison and no query.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import text
from sqlmodel import Session, col, select

from backend.models.knowledge.entities import EntityRelationship

# The same lock order as the edge stamp trigger: both projects, then the entity.
_LOCK_PROJECTS_SQL = text(
    "SELECT id FROM projects WHERE id = ANY(CAST(:ids AS uuid[])) ORDER BY id FOR SHARE"
)
_ARCHIVED_SQL = text("SELECT archived_at IS NOT NULL FROM entities WHERE id = :id FOR SHARE")
_CACHE_KEY = "lodge_foreign_target_archived"


def skips_archived_foreign_target(
    session: Session,
    *,
    project_id: uuid.UUID,
    source_id: uuid.UUID,
    target: Any,
    relationship_type: str,
    relationship_cache: dict[tuple[uuid.UUID, uuid.UUID, str], Any],
) -> bool:
    """True when a new edge to this foreign target must not be created."""

    if target.project_id == project_id or not _archived(session, project_id, target):
        return False
    if relationship_cache.get((source_id, target.id, relationship_type)) is not None:
        return False
    existing = session.scalar(
        select(col(EntityRelationship.id))
        .where(
            col(EntityRelationship.project_id) == project_id,
            col(EntityRelationship.from_entity_id) == source_id,
            col(EntityRelationship.to_entity_id) == target.id,
            col(EntityRelationship.relationship_type) == relationship_type,
        )
        .limit(1)
    )
    return existing is None


def _archived(session: Session, project_id: uuid.UUID, target: Any) -> bool:
    """Whether the entity is archived, locked FOR SHARE until this transaction ends."""

    transaction = session.get_transaction()
    cached = session.info.get(_CACHE_KEY)
    if cached is None or cached[0] is not transaction:
        cached = (transaction, {})
        session.info[_CACHE_KEY] = cached
    states: dict[uuid.UUID, bool] = cached[1]
    if target.id not in states:
        session.execute(_LOCK_PROJECTS_SQL, {"ids": [str(project_id), str(target.project_id)]})
        # A row this session cannot read is left to the stamp trigger, which
        # sees every row.
        states[target.id] = bool(session.scalar(_ARCHIVED_SQL, {"id": target.id}))
    return bool(states[target.id])


__all__ = ["skips_archived_foreign_target"]
