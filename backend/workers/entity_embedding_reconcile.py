"""Dramatiq actor for queued entity-embedding reconciles.

On the ``maintenance`` queue for the same reason ``geo_elevation`` is: a queue
name no deployment lists in ``LODGE_WORKER_QUEUES`` is silently orphaned, and an
orphaned queue presents as "the feature just never runs". ``maintenance``
already carries background convergence work of exactly this shape.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Iterator
from contextlib import contextmanager

import dramatiq
from sqlmodel import Session

logger = logging.getLogger(__name__)


# 6h ceiling: embedding a large project's entities through a remote encoder is
# slow, but a reconcile that has not finished in six hours is stuck rather than
# busy, and leaving the row ``running`` forever hides that from the operator.
@dramatiq.actor(queue_name="background", max_retries=0, time_limit=21_600_000)
def run_entity_embedding_reconcile_actor(
    run_id: str,
    project_branch_id: str | None = None,
) -> None:
    """Bring one project's entity embeddings current in the worker process."""

    import backend.workers.runtime as runtime
    from backend.core.ontology.branch_scope import selected_branch_scope
    from backend.core.project_branches.runtime import resolve_project_branch_argument
    from backend.modules.ontology.identity_resolution.embedding_reconcile_admin import (
        execute_embedding_reconcile,
    )

    try:
        parsed_run_id = uuid.UUID(run_id)
        parsed_branch_id = resolve_project_branch_argument(project_branch_id)
    except (TypeError, ValueError):
        logger.warning("Embedding reconcile rejected: invalid run or branch id")
        return

    runtime.refresh_settings_overrides()

    @contextmanager
    def scoped_session() -> Iterator[Session]:
        with selected_branch_scope(parsed_branch_id):
            with runtime.get_session() as scoped:
                yield scoped

    with selected_branch_scope(parsed_branch_id):
        execute_embedding_reconcile(run_id=parsed_run_id, session_factory=scoped_session)


def enqueue_entity_embedding_reconcile(
    *,
    run_id: uuid.UUID,
    project_branch_id: uuid.UUID | None = None,
) -> None:
    """Queue one reconcile for worker execution. Called after the row commits."""

    if project_branch_id is None:
        from backend.core.ontology.branch_scope import current_project_branch_id

        project_branch_id = current_project_branch_id()
    run_entity_embedding_reconcile_actor.send(
        str(run_id),
        str(project_branch_id) if project_branch_id is not None else None,
    )


__all__ = [
    "enqueue_entity_embedding_reconcile",
    "run_entity_embedding_reconcile_actor",
]
