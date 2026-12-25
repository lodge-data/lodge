"""Dramatiq actor for foundry-style batch entity extraction.

The batch orchestrator runs server-side: the API enqueues one message per batch
on create and on resume, and this actor drains the batch's document scope
through the runner's worker pool. Pause / cancel / resume all flow through the
batch ``status`` column, which the runner re-reads every wave, so the actor
itself needs no cancellation plumbing.
"""

from __future__ import annotations

import logging
import uuid

import dramatiq

logger = logging.getLogger(__name__)


# 24h ceiling: a large corpus can take hours, and the runner is resumable if the
# worker is recycled (a resume re-enqueues and the pool skips finished docs).
@dramatiq.actor(
    queue_name="ontology_extraction",
    max_retries=0,
    time_limit=86_400_000,
    notify_shutdown=True,
)
def run_extraction_batch_actor(
    batch_id: str,
    project_branch_id: str | None = None,
    recovery_dispatch_token: str | None = None,
) -> None:
    """Drain one extraction batch in the worker process."""
    try:
        parsed_batch_id = uuid.UUID(batch_id)
    except ValueError:
        logger.warning("Invalid extraction batch message batch_id=%r", batch_id)
        return

    from backend.workers.runtime import refresh_settings_overrides

    refresh_settings_overrides()

    # Populate the asset/sensor registries the entities dispatch reads.
    import backend.modules.asset_graph.assets  # noqa: F401
    import backend.modules.asset_graph.sensors.concrete  # noqa: F401
    from backend.core.ontology.branch_scope import selected_branch_scope
    from backend.core.project_branches.runtime import resolve_project_branch_argument
    from backend.modules.ontology.extraction_batch.runner import run_extraction_batch

    try:
        parsed_project_branch_id = resolve_project_branch_argument(project_branch_id)
    except ValueError:
        logger.warning("Invalid extraction project_branch_id=%r", project_branch_id)
        return
    try:
        parsed_recovery_token = (
            uuid.UUID(recovery_dispatch_token) if recovery_dispatch_token else None
        )
    except ValueError:
        logger.warning("Invalid extraction recovery token=%r", recovery_dispatch_token)
        return
    with selected_branch_scope(parsed_project_branch_id):
        run_extraction_batch(
            parsed_batch_id,
            recovery_dispatch_token=parsed_recovery_token,
        )


def enqueue_extraction_batch(
    *,
    batch_id: uuid.UUID,
    project_branch_id: uuid.UUID | None = None,
    recovery_dispatch_token: uuid.UUID | None = None,
) -> None:
    """Queue a batch drain. Called on batch create and on resume."""
    if project_branch_id is None:
        from backend.core.ontology.branch_scope import current_project_branch_id

        project_branch_id = current_project_branch_id()
    run_extraction_batch_actor.send(
        str(batch_id),
        str(project_branch_id) if project_branch_id is not None else None,
        str(recovery_dispatch_token) if recovery_dispatch_token is not None else None,
    )


__all__ = ["enqueue_extraction_batch", "run_extraction_batch_actor"]
