"""Background recompute of a project's shared property merge proposals.

Queued by ``merge_proposal_cache`` when a request's inline scan misses its
deadline or the stored proposals predate the project's latest data change.
Runs on the low-priority queue, one at a time per project.
"""

from __future__ import annotations

import logging
import time
import uuid

import dramatiq

logger = logging.getLogger(__name__)

#: A large project scans in well under a minute; the limit only
#: bounds a pathological plan.
TIME_LIMIT_MS = 15 * 60 * 1000
#: Session advisory-lock namespace for "one refresh per project at a time".
_ADVISORY_LOCK_NAMESPACE = 0x6D707270  # "mprp"
_LOCK = "SELECT pg_try_advisory_lock(:namespace, hashtext(:project))"
_UNLOCK = "SELECT pg_advisory_unlock(:namespace, hashtext(:project))"


@dramatiq.actor(queue_name="background", max_retries=0, time_limit=TIME_LIMIT_MS)
def refresh_merge_proposals_actor(project_id: str) -> None:
    """Recompute the project's Main merge proposals and store them for every replica."""

    import sqlalchemy as sa

    import backend.workers.runtime as _runtime
    from backend.core.ontology.branch_scope import selected_branch_scope
    from backend.models.projects.projects import Project
    from backend.modules.ontology.property_values.merge_proposal_cache import (
        refresh_merge_proposals,
        release_merge_proposal_refresh,
    )

    project_uuid = uuid.UUID(project_id)
    lock = {"namespace": _ADVISORY_LOCK_NAMESPACE, "project": project_id}
    try:
        with selected_branch_scope(None), _runtime.get_session() as session:
            locked = session.execute(sa.text(_LOCK), lock).scalar_one()
            if not locked:
                logger.info("merge proposal refresh for project=%s already running", project_id)
                return
            try:
                project = session.get(Project, project_uuid)
                if project is None:
                    return
                started = time.monotonic()
                refresh_merge_proposals(session, project)
                logger.info(
                    "merge proposals refreshed project=%s seconds=%.1f",
                    project_id,
                    time.monotonic() - started,
                )
            finally:
                session.rollback()
                session.execute(sa.text(_UNLOCK), lock)
                session.commit()
    finally:
        release_merge_proposal_refresh(project_uuid)


__all__ = ["refresh_merge_proposals_actor"]
