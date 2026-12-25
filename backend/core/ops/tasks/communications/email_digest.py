"""Scheduled email digest task — ticks hourly, emits per-user
digests when each user's cadence interval has elapsed."""

from __future__ import annotations

import logging

from sqlmodel import Session

from backend.core.ops.audit_log import record_event
from backend.modules.notifications import default_sender, dispatch_email_digests

logger = logging.getLogger(__name__)


def run_scheduled_email_digest(session: Session) -> None:
    result = dispatch_email_digests(session, sender=default_sender())
    logger.info(
        "Scheduled email digest: sent=%d skipped_empty=%d skipped_not_due=%d failed=%d",
        result.sent,
        result.skipped_empty,
        result.skipped_not_due,
        result.failed,
    )
    if result.sent or result.failed:
        record_event(
            session=session,
            event_type="notifications.email_digest.scheduled",
            actor=None,
            actor_email="scheduler",
            details={
                "sent": result.sent,
                "skipped_empty": result.skipped_empty,
                "skipped_not_due": result.skipped_not_due,
                "failed": result.failed,
            },
        )
