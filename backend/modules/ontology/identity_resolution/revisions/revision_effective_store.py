"""Persist and invalidate the materialized effective membership set.

``effective_revision_membership_cte`` walks the revision parent chain and
ranks every delta row on every execution — 0.2-0.3s measured per execution,
on every hot ontology read. Activation computes exactly that answer already;
this module writes it into ``entity_graph_effective_memberships`` inside the
activation transaction so the CTE's fast path can serve it back with one
indexed select.

Two invariants make this safe:

1. **Write-through only at activation.** ``persist_effective_memberships`` is
   called at the end of the read-model refresh, after every membership
   mutation the activation performs (self-loop holdback runs earlier in the
   same transaction).
2. **Any other membership write invalidates.** Every writer of
   ``entity_graph_revision_memberships`` calls
   ``invalidate_effective_memberships`` for the revisions it touched, so a
   revision either has a completion certificate for its current persisted set
   or falls back to the recursive walk. A stale fast path is structurally
   impossible, not merely audited away.

Storage stays bounded: activation prunes the previous active revision's rows
(the walk still serves that revision if anything re-reads it), so a project
holds at most one persisted set.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable

from sqlalchemy import text
from sqlmodel import Session

from backend.models.knowledge.identity_resolution import EntityGraphRevision
from backend.modules.ontology.identity_resolution.revisions.revision_sql import (
    effective_revision_membership_cte,
)

# The include_self_overrides=True superset is stored so BOTH read variants
# filter from one set (False is the same rows minus canonical==member).
_PERSIST_SQL = f"""
WITH RECURSIVE
{
    effective_revision_membership_cte(
        revision_param="revision_id",
        chain_name="persist_revision_chain",
        membership_name="persist_effective_members",
        include_self_overrides=True,
    )
}
INSERT INTO entity_graph_effective_memberships (
    id, tenant_id, created_at, updated_at,
    revision_id, canonical_entity_id, member_entity_id,
    membership_status, source_decision_id
)
SELECT
    gen_random_uuid(), :tenant_id, now(), now(),
    :revision_id, effective.canonical_entity_id, effective.member_entity_id,
    effective.membership_status, effective.source_decision_id
FROM persist_effective_members effective
WHERE effective.canonical_entity_id IS NOT NULL
"""


def persist_effective_memberships(
    session: Session,
    *,
    revision: EntityGraphRevision,
    prune_revision_id: uuid.UUID | None = None,
) -> int:
    """Materialize the walk's answer for one revision; prune the predecessor.

    Deletes first so a forced re-activation is idempotent. The INSERT's CTE
    therefore sees no persisted rows for this revision and computes through
    the walk — which is the point: the stored set is definitionally the
    walk's output, never a copy of a copy.
    """
    invalidate_effective_memberships(session, revision_ids=[revision.id])
    if prune_revision_id is not None and prune_revision_id != revision.id:
        invalidate_effective_memberships(session, revision_ids=[prune_revision_id])
    result = session.execute(
        text(_PERSIST_SQL),
        {"revision_id": revision.id, "tenant_id": revision.tenant_id},
    )
    membership_count = int(getattr(result, "rowcount", 0) or 0)
    session.execute(
        text(
            """
            INSERT INTO entity_graph_effective_membership_completions (
                id, tenant_id, created_at, updated_at, revision_id, membership_count
            ) VALUES (
                gen_random_uuid(), :tenant_id, now(), now(), :revision_id, :membership_count
            )
            """
        ),
        {
            "revision_id": revision.id,
            "tenant_id": revision.tenant_id,
            "membership_count": membership_count,
        },
    )
    return membership_count


def effective_memberships_certified(
    session: Session,
    *,
    revision_id: uuid.UUID | None,
) -> bool:
    """Whether reads of ``revision_id`` are served from its persisted effective set.

    True with no revision (there is nothing to walk). This is the same
    completion row ``effective_revision_membership_cte``'s guard tests, so a
    reader choosing its SQL shape from it sees what the statement will do.
    """
    if revision_id is None:
        return True
    return bool(
        session.execute(
            text(
                """
                SELECT EXISTS (
                    SELECT 1 FROM entity_graph_effective_membership_completions
                    WHERE revision_id = :revision_id
                )
                """
            ),
            {"revision_id": revision_id},
        ).scalar_one()
    )


def invalidate_effective_memberships(
    session: Session,
    *,
    revision_ids: Iterable[uuid.UUID],
) -> None:
    """Drop persisted sets for revisions whose membership deltas changed.

    Cheap by construction: draft revisions (where almost all membership
    writes land) have no persisted rows, so this is one indexed no-op delete
    per revision. Correctness never depends on the caller knowing whether
    rows exist.
    """
    ids = list(dict.fromkeys(revision_ids))
    if not ids:
        return
    session.execute(
        text(
            """
            DELETE FROM entity_graph_effective_membership_completions
            WHERE revision_id = ANY(CAST(:revision_ids AS uuid[]))
            """
        ),
        {"revision_ids": ids},
    )
    session.execute(
        text(
            """
            DELETE FROM entity_graph_effective_memberships
            WHERE revision_id = ANY(CAST(:revision_ids AS uuid[]))
            """
        ),
        {"revision_ids": ids},
    )


__all__ = [
    "invalidate_effective_memberships",
    "persist_effective_memberships",
]
