"""Periodic tasks that finish and clean up organization data exports.

The export worker builds and publishes the archive. These sweeps email the
administrator who asked once it is ready, retrying until the provider accepts
the message, and delete archives whose download window has closed.
"""

from __future__ import annotations

from backend.core.ops.scheduled_tasks.base import PeriodicTask


def data_export_tasks() -> list[PeriodicTask]:
    """Build the organization data export periodic tasks."""
    # Handlers pull in most of the application; import them lazily.
    from backend.modules.tenants.data_export_email import run_scheduled_export_ready_emails
    from backend.modules.tenants.data_export_expiry import run_scheduled_data_export_expiry

    return [
        PeriodicTask(
            name="organization_data_export_ready_email_1m",
            description=(
                "Email the administrator who requested an organization data export "
                "when it is ready to download; retries until the provider accepts it"
            ),
            cron="*/1 * * * *",
            handler=run_scheduled_export_ready_emails,
        ),
        PeriodicTask(
            name="organization_data_export_expiry_15m",
            description=(
                "Delete organization data export archives whose download window has "
                "closed, and any upload left by an export that did not finish"
            ),
            cron="*/15 * * * *",
            handler=run_scheduled_data_export_expiry,
            runs_on_worker=True,
        ),
    ]


__all__ = ["data_export_tasks"]
