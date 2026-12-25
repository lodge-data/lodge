"""Worker that certifies an active revision's effective membership set."""

from __future__ import annotations

import logging
import uuid

import dramatiq

logger = logging.getLogger(__name__)


@dramatiq.actor(queue_name="background", max_retries=0, time_limit=30 * 60 * 1000)
def certify_effective_memberships_actor(revision_id: str) -> None:
    """Persist one active revision's effective set in its own transaction.

    Idempotent: an already certified or no longer active revision is a no-op,
    so a duplicate delivery or a race with activation is harmless.
    """

    import backend.workers.runtime as runtime
    from backend.modules.ontology.identity_resolution.revisions.revision_effective_certify import (
        certify_active_revision,
        release_effective_membership_request,
    )

    try:
        parsed = uuid.UUID(revision_id)
    except ValueError:
        logger.warning("Invalid effective membership revision_id=%r", revision_id)
        return
    try:
        with runtime.get_session() as session:
            count = certify_active_revision(session, revision_id=parsed)
            session.commit()
        if count is not None:
            logger.info("certified effective memberships revision=%s memberships=%d", parsed, count)
    finally:
        release_effective_membership_request(parsed)


__all__ = ["certify_effective_memberships_actor"]
