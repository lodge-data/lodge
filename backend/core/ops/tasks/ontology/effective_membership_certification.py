"""Scheduled backfill of active revisions without a persisted effective set.

Bounded and fast: the handler finds the uncertified active revisions and
requests one certification job each. The persistence runs in the worker job,
off this session and off the scheduler tick.
"""

from __future__ import annotations

import logging

from sqlmodel import Session

logger = logging.getLogger(__name__)

#: Revisions one tick requests, so a large backlog cannot flood the queue.
_MAX_REVISIONS_PER_TICK = 200


def run_scheduled_effective_membership_certification(session: Session) -> None:
    from backend.modules.ontology.active_revision_access import uncertified_active_revisions
    from backend.modules.ontology.identity_resolution.revisions.revision_effective_certify import (
        request_effective_membership_certification,
    )

    revisions = uncertified_active_revisions(session, limit=_MAX_REVISIONS_PER_TICK)
    for revision in revisions:
        request_effective_membership_certification(
            revision_id=revision.revision_id, tenant_id=revision.tenant_id
        )
    if revisions:
        logger.info(
            "effective membership certification requested for %d active revision(s)",
            len(revisions),
        )


__all__ = ["run_scheduled_effective_membership_certification"]
