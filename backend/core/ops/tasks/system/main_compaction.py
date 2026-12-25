"""Queue the next Main compaction slice.

Compaction folds merged members' rows into base in the background
(docs/architecture/project-branch-layered-main.md). One run is live at a time; each run is a
bounded slice and the cursors carry the position, so this tick is what keeps
a multi-day compaction moving: when no run is live it queues the next one,
for the oldest member that is not paused, and offers it to the worker.
"""

from __future__ import annotations

import logging

from sqlmodel import Session

from backend.config import settings
from backend.modules.project_branches.compaction_run_kind import dispatch_compaction_run
from backend.modules.project_branches.compaction_runs import (
    enqueue_next_compaction,
    finalize_stale_compaction_cancellations,
)

logger = logging.getLogger(__name__)


def run_scheduled_main_compaction(session: Session) -> int:
    """Close dead cancelled runs, then queue one run if none is live. Returns runs queued."""

    closed = finalize_stale_compaction_cancellations(session)
    session.commit()
    if closed:
        logger.warning("finalized %d cancelled Main compaction run(s) with no worker", closed)
    if not settings.main_compaction_enabled:
        return 0
    run = enqueue_next_compaction(session)
    session.commit()
    if run is None:
        return 0
    dispatch_compaction_run(run_id=run.id)
    logger.info("queued Main compaction run %s for member %s", run.id, run.branch_id)
    return 1


__all__ = ["run_scheduled_main_compaction"]
