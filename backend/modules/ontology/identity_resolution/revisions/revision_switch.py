"""Switch a project scope's active entity graph revision.

Activation and a merge that promotes a branch's resolution chain both end the
same way: the previous active revision is deactivated (a rewrite it never ran
is superseded), the new one is marked active, its owner's pointer names it,
and its effective membership set is persisted while the previous one's is
pruned, so a project scope holds one persisted set, the active revision's.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable

from sqlmodel import Session

from backend.models.base import utcnow
from backend.models.knowledge.identity_resolution import (
    GRAPH_REVISION_ACTIVE,
    GRAPH_REVISION_INACTIVE,
    EntityGraphRevision,
)
from backend.modules.ontology.active_revision_access import (
    set_active_entity_graph_revision_pointer,
)
from backend.modules.ontology.identity_resolution.revisions.revision_effective_store import (
    persist_effective_memberships,
)
from backend.modules.ontology.identity_resolution.revisions.revision_read_model import (
    READ_MODEL_SYNC_SUPERSEDED,
    mark_read_model_status,
    read_model_is_pending,
)


def deactivate_revisions(
    session: Session, revisions: Iterable[EntityGraphRevision], *, keep: uuid.UUID
) -> bool:
    """Deactivate every revision but ``keep``, flushed before anything is activated."""

    deactivated = False
    for active in revisions:
        if active.id == keep:
            continue
        active.status = GRAPH_REVISION_INACTIVE
        active.deactivated_at = utcnow()
        if read_model_is_pending(active):
            # Its rewrite never ran; the successor's staging folds every pair
            # and re-derives the archive set.
            mark_read_model_status(active, READ_MODEL_SYNC_SUPERSEDED)
        session.add(active)
        deactivated = True
    if deactivated:
        # One active revision per scope: the deactivation lands first.
        session.flush()
    return deactivated


def mark_revision_active(
    session: Session,
    revision: EntityGraphRevision,
    *,
    previous_revision_id: uuid.UUID | None,
    actor_id: uuid.UUID | None = None,
) -> int:
    """Mark ``revision`` active, point its owner at it and persist its effective set.

    Returns the persisted membership count.
    """

    revision.status = GRAPH_REVISION_ACTIVE
    revision.activated_by = actor_id
    revision.deactivated_at = None
    session.add(revision)
    # The revision's owner only: a branch revision moves the branch's pointer
    # and never Main's, which cannot see it.
    set_active_entity_graph_revision_pointer(session, revision=revision)
    session.flush()
    return persist_effective_memberships(
        session, revision=revision, prune_revision_id=previous_revision_id
    )


__all__ = ["deactivate_revisions", "mark_revision_active"]
