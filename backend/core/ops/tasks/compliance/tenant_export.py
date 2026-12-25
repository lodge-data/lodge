"""Scheduled tenant-export dispatcher.

Runs frequently (every 15 min by default). Each tick walks every
``tenant_export_schedules`` row that's enabled, asks croniter
"is this schedule due since last_run_at?", and fires
:func:`run_export` + :func:`apply_retention` per due schedule.

Per-tenant cron rather than one global cron means the dispatcher
itself is the cadence: a tenant can request a Sunday-midnight
schedule and the dispatcher honors it without a service restart.
The trade-off is that the soonest a fresh schedule's first run
fires is one tick after creation — fine at the 15-minute
default.

A tenant whose export takes longer than the tick interval is
fine: croniter compares ``next_run > previous_last_run_at``, so
even if the previous tick ran a slow export the next tick won't
double-fire because ``last_run_at`` was advanced at fire time.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone

from croniter import croniter  # type: ignore[import-untyped]
from sqlmodel import Session, select

from backend.config import settings
from backend.core.ops.audit_log import record_event
from backend.models.tenants.export_schedules import TenantExportSchedule
from backend.modules.tenants.export_runner import (
    SOURCE_SCHEDULED,
    TenantExportError,
    apply_retention,
    run_export,
)

logger = logging.getLogger(__name__)


def _is_due(cron: str, last_run_at: datetime | None, now: datetime) -> bool:
    """Return True if the cron should fire by ``now`` given the
    previous fire time. ``last_run_at=None`` means "never run"
    so the first eligible tick fires."""
    anchor = last_run_at or now.replace(year=2000)
    try:
        it = croniter(cron, anchor)
        next_at = it.get_next(datetime)
    except Exception:  # noqa: BLE001 — bad cron string shouldn't crash dispatcher
        logger.warning("invalid cron %r for tenant export schedule", cron)
        return False
    if next_at.tzinfo is None:
        next_at = next_at.replace(tzinfo=timezone.utc)
    return next_at <= now


def run_scheduled_tenant_exports(session: Session) -> None:
    """Walk every active schedule, fire due ones, apply retention.

    A misconfigured key (``LODGE_TENANT_EXPORT_ENCRYPTION_KEY``
    missing) raises before we touch any tenant — log it and bail
    so the operator gets one clear startup-style error rather
    than a cascade of per-tenant failures.

    Per-tenant errors are recorded on the export row by
    ``run_export`` itself; this dispatcher catches and logs only
    the unexpected exceptions (DB error, etc.) so a single bad
    tenant cannot stop the dispatcher from servicing the rest.
    """
    now = datetime.now(timezone.utc)
    schedules = session.scalars(
        select(TenantExportSchedule).where(TenantExportSchedule.enabled == True)  # noqa: E712
    ).all()
    if not schedules:
        return
    if not settings.tenant_export_encryption_key:
        logger.error(
            "scheduled tenant exports skipped: LODGE_TENANT_EXPORT_ENCRYPTION_KEY is empty"
        )
        return

    fired = 0
    for sched in schedules:
        if not _is_due(sched.cron, sched.last_run_at, now):
            continue
        try:
            row = run_export(
                session,
                sched.tenant_id,
                actor_user_id=None,
                source=SOURCE_SCHEDULED,
            )
        except TenantExportError:
            # Configuration mistake — surface in the audit log
            # then stop the whole tick so the operator sees one
            # clear failure rather than every tenant getting
            # their own row.
            logger.exception("tenant export config error; skipping the rest of this tick")
            return
        except Exception:  # noqa: BLE001 — defensive
            logger.exception(
                "tenant export %s raised; continuing with remaining schedules",
                sched.tenant_id,
            )
            continue

        sched.last_run_at = now
        session.add(sched)
        session.commit()
        fired += 1

        # Retention is per-schedule: each tenant decides how long
        # to keep its archives. Run after every successful export
        # so the most-recent file is included in the count.
        try:
            apply_retention(
                session,
                tenant_id=sched.tenant_id,
                retention_days=sched.retention_days,
            )
        except Exception:  # noqa: BLE001 — best effort
            logger.exception("retention sweep for tenant %s failed", sched.tenant_id)

        record_event(
            session=session,
            event_type="tenant_export.scheduled",
            outcome="success" if row.status == "success" else "failure",
            actor=None,
            actor_email="scheduler",
            target_type="tenant",
            target_id=str(sched.tenant_id),
            details={
                "export_id": str(row.id),
                "size_bytes": row.size_bytes,
                "retention_days": sched.retention_days,
            },
        )

    if fired:
        logger.info("dispatched %d scheduled tenant export(s)", fired)
