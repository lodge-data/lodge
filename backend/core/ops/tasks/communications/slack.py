"""Scheduled Slack delivery task.

Sends notifications where ``delivery='slack' AND sent_at IS NULL`` as direct
messages from each project's Slack connection (see
:mod:`backend.modules.notifications.slack`). Idempotent: every message has a
connector-write receipt, and success stamps ``sent_at``.

Runs on the same 2-minute cadence as the event to notification dispatcher, so
an event reaches Slack within about four minutes.
"""

from __future__ import annotations

import logging

from sqlmodel import Session

from backend.core.ops.audit_log import record_event
from backend.modules.notifications import dispatch_slack

logger = logging.getLogger(__name__)


def run_scheduled_slack_dispatch(session: Session) -> None:
    result = dispatch_slack(session)
    logger.info("Scheduled slack dispatch: sent=%d failed=%d", result.succeeded, result.failed)
    if result.succeeded or result.failed:
        record_event(
            session=session,
            event_type="notifications.slack_dispatch.scheduled",
            actor=None,
            actor_email="scheduler",
            details={"succeeded": result.succeeded, "failed": result.failed},
        )
