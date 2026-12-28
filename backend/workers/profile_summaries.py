"""Worker that writes one record's model summary after a read found it missing.

A read never waits for a model: it serves the record with the plain summary and
queues this. Losing a job costs a nicer paragraph until the next read.
"""

from __future__ import annotations

import logging
import uuid

import dramatiq

logger = logging.getLogger(__name__)


@dramatiq.actor(queue_name="background", max_retries=0, time_limit=2 * 60 * 1000)
def refresh_record_profile_summary(entity_id: str, project_branch_id: str | None = None) -> None:
    from backend.core.ontology.branch_scope import selected_branch_scope
    from backend.core.project_branches.runtime import (
        project_branch_is_active,
        resolve_project_branch_argument,
    )
    from backend.modules.ontology.entity_profiles.summary_refresh import refresh_profile_summary
    from backend.workers.runtime import get_session

    branch_id = resolve_project_branch_argument(project_branch_id)
    with selected_branch_scope(branch_id), get_session() as session:
        if branch_id is not None and not project_branch_is_active(session, branch_id):
            return
        written = refresh_profile_summary(session, uuid.UUID(entity_id))
        session.commit()
    logger.info("record profile summary entity=%s written=%s", entity_id, written)


def enqueue_profile_summary(entity_id: uuid.UUID) -> None:
    """Queue the summary in the branch being read.

    A broker failure is logged and never fails the read.
    """

    from backend.core.ontology.branch_scope import current_project_branch_id

    branch_id = current_project_branch_id()
    try:
        refresh_record_profile_summary.send(
            str(entity_id), str(branch_id) if branch_id is not None else None
        )
    except Exception:  # noqa: BLE001 - the record is already served without it
        logger.warning("profile summary not queued entity=%s", entity_id, exc_info=True)


__all__ = ["enqueue_profile_summary", "refresh_record_profile_summary"]
