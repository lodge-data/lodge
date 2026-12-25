"""Close out project tenant moves whose worker died after somebody cancelled them.

the scheduler's run dispatch sweep fails, flags and reclaims moves on the shared lifecycle,
but it deliberately refuses to re-dispatch a run with a pending cancellation:
restarting a move an operator stopped is not a recovery. That refusal is also
why nothing ends it. A cancelled move whose worker never came back keeps its
lease and keeps the project's single-flight slot, so every later request to
move that project returns the dead run instead of starting a new one -- the
project becomes unmovable until the deadline force-fails it hours later, and
then under the wrong reason. This finalizes it as ``cancelled`` within a tick,
bounded by the same ``reclaim_grace`` the sweep uses so a worker merely slow
inside one long scan is never terminalized under its own writes.

Unlike the mapping-purge finalizer this does not loop branch scopes: a move
belongs to the project, not to a branch, and its run kind is not branch scoped.
"""

from __future__ import annotations

import logging

from sqlmodel import Session

from backend.modules.projects.tenant_reassignment_runs import (
    finalize_stale_tenant_reassignment_cancellations,
)

logger = logging.getLogger(__name__)


def run_scheduled_project_tenant_move_cancellation(session: Session) -> int:
    """Finalize cancelled project moves nobody is running. Returns the count."""

    closed = finalize_stale_tenant_reassignment_cancellations(session)
    session.commit()
    if closed:
        logger.warning(
            "finalized %d cancelled project tenant move(s) whose worker never came back",
            closed,
        )
    return closed


__all__ = ["run_scheduled_project_tenant_move_cancellation"]
