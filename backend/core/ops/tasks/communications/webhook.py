"""Scheduled outbound webhook dispatch.

Sweeps recent DomainEvent rows, matches each against enabled
:class:`WebhookSubscription` rows, and POSTs signed payloads via
``HttpxPoster``. Per-(sub, event) idempotency via the unique
constraint on ``webhook_deliveries`` — overlap between ticks is
safe; rows already terminally-stamped are skipped.

Mirrors the ``slack_task`` pattern so operators have one
mental model for outbound-HTTP scheduled delivery across the
notification + webhook surfaces.
"""

from __future__ import annotations

import logging

from sqlmodel import Session

from backend.core.ops.audit_log import record_event
from backend.modules.webhooks import HttpxPoster, tick

logger = logging.getLogger(__name__)


def run_scheduled_webhook_dispatch(session: Session) -> None:
    result = tick(session, poster=HttpxPoster())
    logger.info(
        "Scheduled webhook dispatch: events=%d attempted=%d sent=%d "
        "transient=%d permanent=%d poisoned=%d",
        result.considered,
        result.attempted,
        result.sent,
        result.transient_failures,
        result.permanent_failures,
        result.poisoned,
    )
    if result.attempted:
        record_event(
            session=session,
            event_type="webhooks.dispatch.scheduled",
            actor=None,
            actor_email="scheduler",
            details={
                "events_considered": result.considered,
                "attempted": result.attempted,
                "sent": result.sent,
                "transient_failures": result.transient_failures,
                "permanent_failures": result.permanent_failures,
                "poisoned": result.poisoned,
            },
        )


__all__ = ["run_scheduled_webhook_dispatch"]
