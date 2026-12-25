"""Periodic tasks that finish self-serve organizations after signup.

Signup creates the Free organization inside the request that signs the person
in, and does nothing slow or external there. These sweeps then send the
welcome email, copy the chosen starting use case and start its AI pipelines
once the organization has connected its AI, retrying until each one is done.
"""

from __future__ import annotations

from backend.config.scheduler import SchedulerSettings
from backend.core.ops.scheduled_tasks.base import PeriodicTask


def self_serve_tasks(settings: SchedulerSettings) -> list[PeriodicTask]:
    """Build the self-serve signup periodic tasks."""
    # Handlers pull in most of the application; import them lazily.
    from backend.modules.tenants.self_serve_credits import retry_free_ai_credits
    from backend.modules.tenants.self_serve_use_cases import (
        apply_pending_use_cases,
        start_ai_pipelines_when_ready,
    )
    from backend.modules.tenants.self_serve_welcome import run_scheduled_welcome_emails

    return [
        PeriodicTask(
            name="self_serve_recovery_1m",
            description=(
                "Grant the included monthly AI credit to new Free and Growth trial "
                "organizations whose grant was refused at signup"
            ),
            cron="*/1 * * * *",
            handler=retry_free_ai_credits,
            enabled=settings.scheduled_self_serve_followups_enabled,
            runs_on_worker=True,
        ),
        PeriodicTask(
            name="self_serve_welcome_email_1m",
            description=(
                "Email each new self-serve organization's admin a welcome with the link "
                "to their workspace; retries until the provider accepts it"
            ),
            cron="*/1 * * * *",
            handler=run_scheduled_welcome_emails,
            enabled=settings.scheduled_self_serve_followups_enabled,
        ),
        PeriodicTask(
            name="self_serve_starting_use_case_1m",
            description=(
                "Copy the starting use case chosen at signup (its definition, the "
                "data a person put into it and frozen copies of its connector tables) "
                "into the new organization and run its non-AI pipelines once"
            ),
            cron="*/1 * * * *",
            handler=apply_pending_use_cases,
            enabled=settings.scheduled_self_serve_followups_enabled,
            runs_on_worker=True,
        ),
        PeriodicTask(
            name="self_serve_use_case_ai_runs_5m",
            description=(
                "Run a copied use case's AI pipelines once, after the organization "
                "connects both its chat and embedding models"
            ),
            cron="*/5 * * * *",
            handler=start_ai_pipelines_when_ready,
            enabled=settings.scheduled_self_serve_followups_enabled,
            runs_on_worker=True,
        ),
    ]


__all__ = ["self_serve_tasks"]
