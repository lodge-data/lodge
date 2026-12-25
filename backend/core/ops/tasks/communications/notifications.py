"""Scheduled notification dispatcher.

Sweeps ``domain_events`` emitted in the lookback window and
materializes ``notifications`` rows for every matching + unpaused
subscription. Idempotent via the
``uq_notification_event_user_delivery`` unique constraint — the
scheduler can re-run as often as it wants and never creates a
duplicate inbox item.

Scoped to stay well under the scheduler's one-minute tick: the
reader caps at 1000 events per run and the subscriptions matcher
is one query per event. For a project with heavy activity the
cap kicks in; next tick picks up the remainder. Not a correctness
issue — just back-pressure.
"""

from __future__ import annotations

import logging

from sqlmodel import Session

from backend.core.ops.audit_log import record_event
from backend.modules.notifications import dispatch_recent_events

logger = logging.getLogger(__name__)


def run_scheduled_notification_dispatch(session: Session) -> None:
    stats = dispatch_recent_events(session)
    logger.info(
        "Scheduled notification dispatch: scanned=%d created=%d",
        stats["events_scanned"],
        stats["notifications_created"],
    )
    if stats["notifications_created"] > 0:
        record_event(
            session=session,
            event_type="notifications.dispatch.scheduled",
            actor=None,
            actor_email="scheduler",
            details=stats,
        )
