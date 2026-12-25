"""Periodic tasks that deliver communications out of Lodge.

Notifications, digests, Slack, webhooks, and inbound reply correlation are
one cluster: each one moves information across the boundary between Lodge and
a person or another system, and each is a sweep with the same retry posture.
"""

from __future__ import annotations

from backend.config.scheduler import SchedulerSettings
from backend.core.ops.scheduled_tasks.base import PeriodicTask, resolve_cron


def communications_tasks(settings: SchedulerSettings) -> list[PeriodicTask]:
    """Build the communications-domain periodic tasks."""
    # Handlers are imported inside the function because they pull in most of
    # the application, and the registry is built during startup.
    from backend.core.ops.tasks.communications.email_digest import (
        run_scheduled_email_digest,
    )
    from backend.core.ops.tasks.communications.notifications import (
        run_scheduled_notification_dispatch,
    )
    from backend.core.ops.tasks.communications.reply_correlation import (
        run_scheduled_reply_correlation,
    )
    from backend.core.ops.tasks.communications.slack import run_scheduled_slack_dispatch
    from backend.core.ops.tasks.communications.webhook import (
        run_scheduled_webhook_dispatch,
    )
    from backend.modules.communications.outbox import OUTBOX_TASK_NAME, run_scheduled_outbox

    return [
        PeriodicTask(
            name=OUTBOX_TASK_NAME,
            description="Deliver one due message per enabled project email queue",
            cron="* * * * *",
            handler=run_scheduled_outbox,
            runs_on_worker=True,
        ),
        PeriodicTask(
            name="reply_correlation_5m",
            description=(
                "Join inbound Gmail threads back to the operational objects "
                "whose send started them, so awaiting_reply can advance"
            ),
            cron=resolve_cron(
                "*/5 * * * *",
                settings.scheduled_reply_correlation_cron,
            ),
            handler=run_scheduled_reply_correlation,
            enabled=settings.scheduled_reply_correlation_enabled,
        ),
        PeriodicTask(
            name="notifications_dispatch_2m",
            description=(
                "Sweep recent domain_events and materialize notification "
                "rows for every matching + unpaused subscription"
            ),
            cron=resolve_cron(
                "*/2 * * * *",
                settings.scheduled_notifications_dispatch_cron,
            ),
            handler=run_scheduled_notification_dispatch,
            enabled=settings.scheduled_notifications_dispatch_enabled,
        ),
        PeriodicTask(
            name="email_digest_1h",
            description=(
                "Hourly tick; emits per-user digest emails when each "
                "user's cadence interval (daily or weekly) has elapsed"
            ),
            cron=resolve_cron(
                "15 * * * *",
                settings.scheduled_email_digest_cron,
            ),
            handler=run_scheduled_email_digest,
            enabled=settings.scheduled_email_digest_enabled,
        ),
        PeriodicTask(
            name="slack_dispatch_2m",
            description=(
                "Send pending delivery=slack notifications as direct "
                "messages from each project's Slack connection; retries "
                "transient failures up to MAX_SEND_ATTEMPTS"
            ),
            cron=resolve_cron(
                "*/2 * * * *",
                settings.scheduled_slack_dispatch_cron,
            ),
            handler=run_scheduled_slack_dispatch,
            enabled=settings.scheduled_slack_dispatch_enabled,
        ),
        PeriodicTask(
            name="webhook_dispatch_2m",
            description=(
                "Sweep recent domain_events, match enabled "
                "webhook_subscriptions, POST HMAC-signed payloads; "
                "one idempotent row per (sub, event) with exp-backoff "
                "retries up to MAX_SEND_ATTEMPTS"
            ),
            cron=resolve_cron(
                "*/2 * * * *",
                settings.scheduled_webhook_dispatch_cron,
            ),
            handler=run_scheduled_webhook_dispatch,
            enabled=settings.scheduled_webhook_dispatch_enabled,
        ),
    ]


__all__ = ["communications_tasks"]
