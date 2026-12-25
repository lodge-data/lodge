"""Set-based reads and deletes shared by the destructive ontology purges."""

from __future__ import annotations

import uuid
from typing import Any, Iterable, Mapping

from sqlalchemy import any_ as sa_any
from sqlalchemy import case, delete, or_, update
from sqlalchemy import cast as sa_cast
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlmodel import Session, col, select

from backend.core.ontology.branch_change_tracking import tracked_kind
from backend.core.ontology.branch_scope import current_project_branch_id
from backend.core.ontology.branch_visibility import owned_by_clause
from backend.core.ontology.purge.batching import id_batches
from backend.models.base import utcnow
from backend.models.knowledge.entities import (
    ARCHIVE_REASON_SOURCE_REMOVED,
    Entity,
    EntityRelationship,
)
from backend.modules.ontology.foreign_inbound import tombstone_archived_with_inbound_links
from backend.modules.ontology.relationship_contributions.branch_cleanup import (
    record_branch_relationship_deletions,
)
from backend.modules.project_branches.branches import record_branch_changes_bulk

# ORM-enabled bulk DELETE/UPDATE default to synchronizing the Session's
# identity map, which appends ``RETURNING <pk>`` and streams every deleted
# row back so SQLAlchemy can evict it. On a purge that is 100K+ rows
# returned and processed in Python PER statement — the reason a mid-purge
# backend sat ``idle in transaction / wait=Client`` with Postgres idle.
# The purge owns its transaction and the caller commits immediately after,
# so there is no in-memory state worth synchronizing.
NO_SYNC = {"synchronize_session": False}


def tenant_filter(stmt: Any, model: Any, tenant_id: uuid.UUID | None) -> Any:
    tenant_col = col(model.tenant_id)
    if tenant_id is None:
        return stmt.where(tenant_col.is_(None))
    return stmt.where(or_(tenant_col == tenant_id, tenant_col.is_(None)))


def tenant_rows(session: Session, stmt: Any, model: Any, tenant_id: uuid.UUID | None) -> list[Any]:
    return list(session.execute(tenant_filter(stmt, model, tenant_id)).all())


def tenant_ids(
    session: Session, stmt: Any, model: Any, tenant_id: uuid.UUID | None
) -> list[uuid.UUID]:
    return list(session.scalars(tenant_filter(stmt, model, tenant_id)).all())


def id_in(id_col: Any, row_ids: Iterable[uuid.UUID]) -> Any:
    """``id_col = ANY(:ids)``, the single-array-parameter form of ``IN``.

    ``col.in_(ids)`` expands to one bind parameter PER id. A purge collects
    100K+ ids, and SQLAlchemy compiling 100K binds plus psycopg2
    interpolating them into a multi-megabyte statement is pathological on
    the CLIENT: the backend sits ``idle in transaction / wait=Client``
    while Python marshals. One array parameter makes compile and send cost stop
    scaling with set size.
    """
    return id_col == sa_any(sa_cast(list(row_ids), ARRAY(PG_UUID(as_uuid=True))))


def delete_ids(session: Session, model: Any, row_ids: list[uuid.UUID]) -> None:
    if model is Entity:
        # Purges archive entity rows. A hard delete must go through
        # ``tombstone_entities`` so the id keeps explaining itself.
        raise ValueError("purges archive entities; they never hard-delete them")
    # Batched: statement_timeout cancels per statement, and the cancellation
    # rolls the whole purge back to nothing.
    for batch in id_batches(row_ids):
        session.execute(
            delete(model).where(id_in(col(model.id), batch)),
            execution_options=NO_SYNC,
        )


def archive_entities(
    session: Session,
    project_id: uuid.UUID,
    ids_by_reason: Mapping[str, Iterable[uuid.UUID]],
) -> None:
    """Archive the purged entities of ``project_id`` and tombstone the ones other projects link to.

    Set-based: one UPDATE per batch instead of a per-entity ORM write. Each id
    is listed under the reason its tombstone gives, so a linking project reads
    "deleted record" and why (rule 6).
    """

    archived_at = utcnow()
    for reason, reason_ids in ids_by_reason.items():
        ids = list(reason_ids)
        for batch in id_batches(ids):
            session.execute(
                update(Entity)
                .where(id_in(col(Entity.id), batch))
                .values(
                    archived_at=archived_at,
                    # A record archived earlier, as by a merge, keeps its reason.
                    archived_reason=case(
                        (col(Entity.archived_at).is_(None), ARCHIVE_REASON_SOURCE_REMOVED),
                        else_=col(Entity.archived_reason),
                    ),
                ),
                execution_options=NO_SYNC,
            )
        tombstone_archived_with_inbound_links(session, project_id, ids, reason=reason)


def delete_ledgered_ids(
    session: Session,
    model: Any,
    row_ids: list[uuid.UUID],
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
) -> None:
    """Delete rows of a branch-ledger kind, recording the branch's own first.

    A Core delete never reaches the write guard. Without its own marker a
    branch row the purge removed stays a live ``created`` change for a row
    that no longer exists, which the branch can still commit and merge never
    can. Only rows the selected branch owns are physically deleted, so only
    those are marked.
    """

    if model is EntityRelationship:
        record_branch_relationship_deletions(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
            relationship_ids=set(row_ids),
        )
    else:
        _record_branch_deletions(
            session, model, row_ids, project_id=project_id, tenant_id=tenant_id
        )
    delete_ids(session, model, row_ids)


def _record_branch_deletions(
    session: Session,
    model: Any,
    row_ids: list[uuid.UUID],
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
) -> None:
    branch_id = current_project_branch_id()
    tracked = tracked_kind(model.__tablename__)
    if branch_id is None or tracked is None:
        return
    name_column = col(getattr(model, tracked.name_column or "id"))
    for batch in id_batches(row_ids):
        owned = session.execute(
            select(col(model.id), name_column)
            .where(
                id_in(col(model.id), batch),
                col(model.project_id) == project_id,
                owned_by_clause(model, branch_id),
            )
            .execution_options(include_all_project_branches=True)
        ).all()
        record_branch_changes_bulk(
            session,
            project_id=project_id,
            tenant_id=tenant_id,
            rows=[
                {
                    "resource_kind": tracked.kind,
                    "resource_id": row_id,
                    "display_name": str(name or tracked.display_name),
                    "change_type": "deleted",
                }
                for row_id, name in owned
            ],
        )


__all__ = [
    "NO_SYNC",
    "archive_entities",
    "delete_ids",
    "delete_ledgered_ids",
    "id_in",
    "tenant_filter",
    "tenant_ids",
    "tenant_rows",
]
