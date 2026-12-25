"""Metering tasks kept out of the central scheduler registry."""

from __future__ import annotations

from datetime import timedelta

from backend.config import settings
from backend.core.ops.scheduled_tasks.base import (
    LONG_RUNNING_STATEMENT_TIMEOUT_MS,
    PeriodicTask,
    resolve_cron,
)


def metering_tasks() -> list[PeriodicTask]:
    # Keep task handlers lazy: several initialize object-storage and ontology
    # modules whose package exports refer back to one another during startup.
    from backend.core.ops.tasks.metering.active_users import (
        run_scheduled_active_users_metering,
    )
    from backend.core.ops.tasks.metering.billing import (
        run_scheduled_allowance_alerts,
        run_scheduled_invoice_drafts,
        run_scheduled_reservation_expiry,
        run_scheduled_usage_balance_fold,
    )
    from backend.core.ops.tasks.metering.database import run_scheduled_database_metering
    from backend.core.ops.tasks.metering.storage import run_scheduled_storage_metering
    from backend.modules.billing.growth_trial import run_growth_trial_expiry
    from backend.modules.billing.tasks import run_daily_billing, run_dunning
    from backend.modules.metering.azure_worker_recovery import recover_one_worker_slot
    from backend.modules.metering.worker_slot_recovery import recover_one_vm_worker_slot
    from backend.modules.tenants.organization_purge import run_organization_purge

    return [
        PeriodicTask(
            name="azure_worker_slot_recovery_1m",
            description="Release worker slots only after Azure confirms their execution ended",
            cron="*/1 * * * *",
            handler=recover_one_worker_slot,
        ),
        PeriodicTask(
            name="vm_worker_slot_recovery_1m",
            description="Release worker slots only after their supervised process tree stops",
            cron="*/1 * * * *",
            handler=recover_one_vm_worker_slot,
        ),
        PeriodicTask(
            name="storage_metering_30m",
            description=(
                "Sample object_storage.usage() and write a storage_bytes gauge event into "
                "the usage_events stream. No-op when metering_enabled=false"
            ),
            cron=resolve_cron("0 */6 * * *", settings.scheduled_storage_metering_cron),
            handler=run_scheduled_storage_metering,
            enabled=settings.scheduled_storage_metering_enabled,
            # Listing every object can take minutes. Inline it would hold the
            # scheduler tick that long, so every queued run's dispatch
            # reservation would lapse and fair materialization turns would fall
            # back to broker order.
            runs_on_worker=True,
        ),
        PeriodicTask(
            name="database_metering_30m",
            description=(
                "Sample PostgreSQL physical storage and write database_bytes gauges for "
                "the deployment and statistics-attributed tenants. No-op when "
                "metering_enabled=false"
            ),
            cron=resolve_cron("15,45 * * * *", settings.scheduled_database_metering_cron),
            handler=run_scheduled_database_metering,
            enabled=settings.scheduled_database_metering_enabled,
        ),
        PeriodicTask(
            name="active_users_metering_1h",
            description=(
                "Count distinct actor_ids on domain_events in the trailing window per "
                "tenant; write one active_users gauge event per tenant. No-op when "
                "metering_enabled=false"
            ),
            cron=resolve_cron("0 * * * *", settings.scheduled_active_users_metering_cron),
            handler=run_scheduled_active_users_metering,
            enabled=settings.scheduled_active_users_metering_enabled,
        ),
        PeriodicTask(
            name="usage_reservation_expiry_1h",
            description=(
                "Settle usage reservations whose request, operation, or connection has outlived "
                "its hard runtime ceiling. No-op when metering_enabled=false"
            ),
            cron="20 * * * *",
            handler=run_scheduled_reservation_expiry,
        ),
        PeriodicTask(
            name="usage_balance_fold_1m",
            description=(
                "Add settled usage admissions to the current-window balances. Reads "
                "stay exact without it (they add unfolded rows); it keeps them cheap"
            ),
            cron="*/1 * * * *",
            handler=run_scheduled_usage_balance_fold,
        ),
        PeriodicTask(
            name="usage_allowance_alerts_15m",
            description=(
                "Notify administrators once per month when a tenant reaches 80% or 100% "
                "of an allowance. No-op when metering_enabled=false"
            ),
            cron="*/15 * * * *",
            handler=run_scheduled_allowance_alerts,
        ),
        PeriodicTask(
            name="tenant_invoice_drafts_daily",
            description=(
                "Draft last month's invoice for each billable tenant that lacks one and "
                "notify system administrators. No-op when metering_enabled=false"
            ),
            cron="10 2 * * *",
            handler=run_scheduled_invoice_drafts,
        ),
        PeriodicTask(
            name="stripe_billing_daily",
            description=(
                "Finalize and charge last month for Stripe-billed tenants, then reconcile "
                "every unsettled Stripe invoice. No-op without LODGE_STRIPE_SECRET_KEY"
            ),
            cron="40 2 * * *",
            handler=run_daily_billing,
            # Stripe calls per tenant must not hold the shared scheduler tick.
            runs_on_worker=True,
        ),
        PeriodicTask(
            name="billing_dunning_1h",
            description=(
                "Make a tenant read-only once it has stayed past due for the seven-day "
                "grace period after a failed payment"
            ),
            cron="5 * * * *",
            handler=run_dunning,
        ),
        PeriodicTask(
            name="growth_trial_expiry_daily",
            description=(
                "Move every cardless Growth trial that ended without an upgrade to the "
                "Free plan. Its data stays; new projects and people past Free's limits "
                "are refused"
            ),
            cron="25 0 * * *",
            handler=run_growth_trial_expiry,
        ),
        PeriodicTask(
            name="organization_purge_1m",
            description=(
                "Remove the stored files, data tables and rows of every organization its "
                "own administrator deleted. A failed purge is retried on the next run"
            ),
            cron="*/1 * * * *",
            handler=run_organization_purge,
            # Deleting stored files and a large organization's rows grows with
            # the organization; it must not hold the shared scheduler tick.
            runs_on_worker=True,
            running_timeout=timedelta(hours=2),
            statement_timeout_ms=LONG_RUNNING_STATEMENT_TIMEOUT_MS,
        ),
    ]


__all__ = ["metering_tasks"]
