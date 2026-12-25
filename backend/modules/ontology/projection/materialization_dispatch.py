"""Avoid offering new materialization work during a known worker rollout."""

from __future__ import annotations

import uuid

from sqlalchemy import text, update
from sqlmodel import col

from backend.config import settings
from backend.core.ops.queue_admission import pause_key
from backend.models.tables.tabular_ontology import TabularOntologyMaterializationRun

ROLLOUT_BLOCKED_REASON = "Waiting for worker update"


def defer_for_worker_rollout(*, run_id: uuid.UUID, project_branch_id: uuid.UUID | None) -> bool:
    """Leave deferred runs to their existing dispatch reservation and recovery.

    This producer preflight saves cold starts; the worker's atomic admission
    remains authoritative if the rollout starts after the check. Redis errors
    propagate so an unavailable admission service never looks like an unpause.
    """
    fence = settings.materialization_dispatch_rollout_fence
    if not fence:
        return False

    from backend.workers import broker
    from backend.workers.runtime import get_session

    paused = bool(broker.client.exists(pause_key(fence)))
    run = TabularOntologyMaterializationRun
    with get_session() as session:
        session.execute(text("SET LOCAL statement_timeout = '5s'"))
        session.execute(text("SET LOCAL lock_timeout = '1s'"))
        statement = update(run).where(
            col(run.id) == run_id,
            col(run.project_branch_id).is_not_distinct_from(project_branch_id),
            col(run.status) == "queued",
            col(run.lease_token).is_(None),
        )
        if paused:
            statement = statement.where(
                col(run.cancel_requested_at).is_(None),
                col(run.blocked_reason).is_distinct_from(ROLLOUT_BLOCKED_REASON)
            ).values(blocked_reason=ROLLOUT_BLOCKED_REASON)
        else:
            statement = statement.where(col(run.blocked_reason) == ROLLOUT_BLOCKED_REASON).values(
                blocked_reason=None
            )
        session.execute(statement, execution_options={"synchronize_session": False})
        session.commit()
    return paused
