"""Apply the entity read model after a revision is already active.

Activation commits memberships, the integrity verdict and the active status
in one short transaction; the entity rewrite that denormalizes that graph
into ``entities`` runs here afterwards, one committed batch at a time. The
revision carries its own sync state so an interrupted rewrite (cancel, crash,
deploy) is finished by whoever next needs the read model to be current: the
resolution preflight, before any ``archived_at``-dependent read it makes, and
the fixpoint loop after every pass commit.

The rewrite runs on one pinned database connection. Postgres temp tables
belong to the connection, and a session bound to a pooled engine may come
back from ``commit()`` on a different one; the staging tables would then be
gone mid-rewrite. A session bound to a connection keeps it across commits.

Reads that go through the effective-membership overlay are consistent from
the activation commit; reads that filter ``entities.archived_at`` directly
(search, projections, materialization readers) converge as the sync commits.

The rewrite archives merged records and updates survivors. When the
project's access rules depend on those records, the database admits each
write only under a person's current authority. The activating person is
used when they still hold it. A merge with no signed-in person activates
with no one, and authority can be withdrawn after activation, so the person
who started the run finishing the rewrite is tried next. When neither holds it, the run
stops with ``PendingRewriteNeedsAuthority`` before it writes anything.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import Connection
from sqlmodel import Session

from backend.models.knowledge.identity_resolution import (
    GRAPH_REVISION_ACTIVE,
    EntityGraphRevision,
)
from backend.modules.ontology.active_revision_access import active_entity_graph_revision
from backend.modules.ontology.identity_resolution.revisions.revision_read_model import (
    READ_MODEL_SYNC_APPLIED,
    READ_MODEL_SYNC_SUPERSEDED,
    ActivationRunProgress,
    drop_read_model_temp_tables,
    mark_read_model_status,
    pending_previous_revision_id,
    read_model_is_pending,
    stage_read_model_membership_tables,
)
from backend.modules.ontology.identity_resolution.revisions.revision_read_model_apply import (
    apply_read_model,
)
from backend.modules.permissions.data_access.resolution_authority import (
    resolution_actor_admitted,
    resolution_rules,
)

logger = logging.getLogger(__name__)


class PendingRewriteNeedsAuthority(RuntimeError):
    """No one whose authority covers the owed rewrite of protected records is running it."""


def _needs_authority_message(revision: EntityGraphRevision, run_actor_id: uuid.UUID | None) -> str:
    who = (
        "this run started automatically, so no one's authority covers those changes"
        if run_actor_id is None
        else "the person who started this run can't change them"
    )
    return (
        f"Duplicates can't finish applying resolution #{revision.revision_number}. "
        f"It merges records that this project's access rules depend on, and {who}. "
        "Run Duplicates as someone who manages this project's access rules to finish it."
    )


def rewrite_actor(
    session: Session,
    *,
    revision: EntityGraphRevision,
    run_actor_id: uuid.UUID | None,
) -> uuid.UUID | None:
    """The person whose current authority admits the owed rewrite.

    In a project without access rules on records, everyone is admitted and the
    activating person is returned unchanged (possibly no one).
    """

    if not resolution_rules(session, revision.project_id):
        return revision.activated_by
    for candidate in dict.fromkeys((revision.activated_by, run_actor_id)):
        if candidate is not None and resolution_actor_admitted(
            session, revision.project_id, candidate
        ):
            return candidate
    raise PendingRewriteNeedsAuthority(_needs_authority_message(revision, run_actor_id))


@contextmanager
def pinned_session(session: Session) -> Iterator[Session]:
    """A session whose connection survives every ``commit()``.

    A session already bound to a connection (the test harness) is used as
    is. One bound to an engine gets a dedicated connection for the block.
    """

    bind = session.get_bind()
    if isinstance(bind, Connection):
        yield session
        return
    with bind.connect() as connection, Session(bind=connection) as pinned:
        yield pinned


def apply_pending_read_model(
    session: Session,
    *,
    revision: EntityGraphRevision,
    run_progress: ActivationRunProgress | None,
    run_actor_id: uuid.UUID | None,
) -> None:
    """Finish the rewrite for an active revision, committing every batch.

    ``run_actor_id`` is the person who started the run finishing the rewrite,
    or None for an automatic run (see ``rewrite_actor``).

    Statements are idempotent, so a partial earlier attempt costs only the
    re-scan of rows already in their final state. ``revision`` is refreshed
    from the caller's session when the rewrite is recorded.
    """

    if not read_model_is_pending(revision):
        return
    if revision.status != GRAPH_REVISION_ACTIVE:
        # Deactivated before its rewrite ran. The successor was staged
        # against a predecessor whose rewrite never applied, so it folds every
        # pair itself and its archive set re-derives from ``archived_at``.
        mark_read_model_status(revision, READ_MODEL_SYNC_SUPERSEDED)
        session.add(revision)
        session.commit()
        return
    revision_id = revision.id
    actor_id = rewrite_actor(session, revision=revision, run_actor_id=run_actor_id)
    if not isinstance(session.get_bind(), Connection):
        # The lookup opened a transaction on the caller's pooled connection.
        # Release it before pinning the rewrite connection, leaving capacity
        # for progress/cancellation and lease heartbeats in a two-slot pool.
        session.commit()
    with pinned_session(session) as apply_session:
        target = (
            revision
            if apply_session is session
            else apply_session.get(EntityGraphRevision, revision_id)
        )
        if target is None:
            raise RuntimeError(f"entity graph revision {revision_id} is missing")
        staging = stage_read_model_membership_tables(
            apply_session,
            revision=target,
            previous_revision_id=pending_previous_revision_id(target),
        )
        apply_session.commit()
        try:
            apply_read_model(
                apply_session,
                staging=staging,
                actor_id=actor_id,
                run_progress=run_progress,
                commit_each_batch=True,
            )
            mark_read_model_status(target, READ_MODEL_SYNC_APPLIED, actor_id=actor_id)
            apply_session.add(target)
            apply_session.commit()
        finally:
            apply_session.rollback()
            drop_read_model_temp_tables(apply_session)
            apply_session.commit()
    if target is not revision:
        session.refresh(revision)


def complete_pending_read_model(
    session: Session,
    *,
    project_id: uuid.UUID,
    run_progress: ActivationRunProgress | None,
    run_actor_id: uuid.UUID | None,
) -> bool:
    """Apply the active revision's rewrite if it is still owed.

    Called at the top of every resolution run and after every fixpoint pass
    commit: the pipeline's blocking, claims and active-entity counts read
    ``archived_at`` directly, so they must not run against a half-applied
    graph. ``run_actor_id`` is the person who started that run. Returns
    whether work was done.
    """

    revision = active_entity_graph_revision(session, project_id=project_id)
    if revision is None or not read_model_is_pending(revision):
        return False
    logger.info(
        "Applying entity read model for revision %s (project %s)",
        revision.id,
        project_id,
    )
    apply_pending_read_model(
        session, revision=revision, run_progress=run_progress, run_actor_id=run_actor_id
    )
    return True


__all__ = [
    "PendingRewriteNeedsAuthority",
    "apply_pending_read_model",
    "complete_pending_read_model",
    "pinned_session",
    "rewrite_actor",
]
