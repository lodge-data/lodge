"""Backup schedule and DR-readiness admin routes.

Gated on ``tenant.retention.manage``, not ``tenant.settings.write``: the
payload is ``enabled``, ``cron`` and ``retention_count``, which is backup
retention control rather than tenant configuration. The distinction is the
whole point of naming capabilities -- an operator who composes a narrow
role for feature flags and quotas must not thereby be able to set
``enabled=False`` and end the tenant's recoverability.

And tenant-scoped rather than ``require_system_admin``, which is
forced rather than chosen: a schedule is addressed by ``X-Tenant-Id``, and
``is_system_admin_request`` requires NO ambient tenant. A system-admin gate
here would refuse the platform operator the moment they named the tenant
whose schedule they meant, so it breaks the feature for everyone rather
than confining it. Backup RESTORE and the DR drills stay system-admin --
those are platform operations with no per-tenant addressing.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Optional

from croniter import croniter
from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel
from sqlmodel import Session, col, select

import backend.core.ops.backup as backup_ops
from backend.api.auth import require_system_admin
from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import get_session, parse_actor
from backend.config import settings
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import get_tenant_id
from backend.core.ops.audit_log import record_event
from backend.models.audit.logs import AuditLog
from backend.models.operations.backup_schedules import (
    SCHEDULE_ROW_ID,
    BackupScheduleConfig,
    BackupScheduleRead,
    BackupScheduleUpdate,
)

router = APIRouter()


def _schedule_to_read(row: BackupScheduleConfig) -> BackupScheduleRead:
    return BackupScheduleRead(
        enabled=row.enabled,
        cron=row.cron,
        retention_count=row.retention_count,
        updated_at=row.updated_at,
        updated_by=row.updated_by,
        tenant_id=row.tenant_id,
    )


def _load_global_schedule(session: Session) -> Optional[BackupScheduleConfig]:
    """Return the global (NULL-tenant) schedule row, whatever its key.

    ``SCHEDULE_ROW_ID`` is the key this API *writes*, but it is not what makes
    the row unique: ``uq_backup_schedule_tenant`` does, on ``tenant_id`` with
    NULLS NOT DISTINCT. A global row created by any other path -- a fixture, a
    migration, an earlier build -- carries its own id, and looking it up by the
    sentinel then finds nothing. That was not a harmless miss: the read fell
    through to the hard-coded defaults, so the admin UI reported a retention
    the scheduler was not using, and the write tried to INSERT a second global
    row and died on the constraint. Resolving on the uniqueness key instead
    means this API sees and edits the row that is actually in force.
    """
    return session.scalars(
        select(BackupScheduleConfig).where(col(BackupScheduleConfig.tenant_id).is_(None))
    ).one_or_none()


def _load_effective_schedule(session: Session) -> Optional[BackupScheduleConfig]:
    """Return the most-specific schedule row for the current request scope.

    Resolution order (most specific wins):
      1. Per-tenant row (tenant_id = current request's tenant_id)
      2. Global row (tenant_id IS NULL)

    Returns None when neither exists so the caller falls through to
    settings defaults.
    """
    tenant_id = get_tenant_id()
    if tenant_id is not None:
        tenant_row = session.scalars(
            select(BackupScheduleConfig).where(BackupScheduleConfig.tenant_id == tenant_id)
        ).one_or_none()
        if tenant_row is not None:
            return tenant_row
    return _load_global_schedule(session)


@router.get("/schedule", response_model=BackupScheduleRead)
def get_backup_schedule(
    _admin: AuthUser = Depends(require_tenant_capability("tenant.retention.manage")),
) -> BackupScheduleRead:
    """Return the effective backup schedule for the current scope.

    When the request carries a tenant context (X-Tenant-Id header),
    a per-tenant row is preferred over the global default. Falls back
    to deployment defaults when no DB row exists for the scope.
    """
    with get_session() as session:
        row = _load_effective_schedule(session)
    if row is not None:
        return _schedule_to_read(row)
    return BackupScheduleRead(
        enabled=settings.scheduled_backup_enabled,
        cron=settings.scheduled_backup_cron,
        retention_count=7,
        updated_at=None,
        updated_by=None,
    )


@router.put("/schedule", response_model=BackupScheduleRead)
def update_backup_schedule(
    body: BackupScheduleUpdate,
    request: Request,
    _admin: AuthUser = Depends(require_tenant_capability("tenant.retention.manage")),
) -> BackupScheduleRead:
    """Upsert the backup schedule for the current scope.

    When the request carries a tenant context (X-Tenant-Id), writes
    a per-tenant row. Without tenant context, writes the global row
    (keyed on SCHEDULE_ROW_ID sentinel).

    The scheduler reads the DB config on every tick so changes take
    effect at the next scheduled run with no service restart.
    """
    _validate_cron(body.cron)
    actor_id = parse_actor(_admin)
    tenant_id = get_tenant_id()
    with get_session() as session:
        if tenant_id is not None:
            # Per-tenant upsert — look up by tenant_id, not by PK.
            row = session.scalars(
                select(BackupScheduleConfig).where(BackupScheduleConfig.tenant_id == tenant_id)
            ).one_or_none()
            if row is None:
                row = BackupScheduleConfig(
                    id=uuid.uuid4(),
                    tenant_id=tenant_id,
                    enabled=body.enabled,
                    cron=body.cron,
                    retention_count=body.retention_count,
                    updated_by=actor_id,
                )
                session.add(row)
            else:
                row.enabled = body.enabled
                row.cron = body.cron
                row.retention_count = body.retention_count
                row.updated_by = actor_id
        else:
            # Global singleton — found on the uniqueness key, created on the
            # sentinel. An existing row keeps whatever id it was created with.
            row = _load_global_schedule(session)
            if row is None:
                row = BackupScheduleConfig(
                    id=SCHEDULE_ROW_ID,
                    tenant_id=None,
                    enabled=body.enabled,
                    cron=body.cron,
                    retention_count=body.retention_count,
                    updated_by=actor_id,
                )
                session.add(row)
            else:
                row.enabled = body.enabled
                row.cron = body.cron
                row.retention_count = body.retention_count
                row.updated_by = actor_id
        record_event(
            session=session,
            event_type="backup.schedule.update",
            actor=_admin,
            target_type="backup_schedule",
            ip_address=request.client.host if request.client else None,
            user_agent=request.headers.get("user-agent"),
            details={
                "enabled": body.enabled,
                "cron": body.cron,
                "retention_count": body.retention_count,
                **({"tenant_id": str(tenant_id)} if tenant_id else {}),
            },
        )
        session.commit()
        session.refresh(row)
        return _schedule_to_read(row)


class BackupDRReadinessResponse(BaseModel):
    """Disaster-recovery readiness snapshot for the backup subsystem.

    ``ready`` is True when all of the following hold:
      - Backup schedule is enabled
      - At least one backup file exists
      - Most recent backup is at most ``max_backup_age_hours`` old
      - The most recent verified backup passed integrity check

    Each sub-field provides the raw data behind the verdict so
    the admin UI can show actionable details.
    """

    ready: bool
    backup_schedule_enabled: bool
    backup_verify_enabled: bool
    backup_count: int
    most_recent_backup_age_hours: float | None = None
    most_recent_verified_at: str | None = None
    most_recent_verify_passed: bool | None = None
    retention_count: int
    notes: list[str]


#: How long a scheduled dump may take before its absence counts as missed.
_DUMP_ALLOWANCE_HOURS = 2.0


def _scheduled_backup_gap_hours() -> float:
    """Longest gap between the scheduled backup's next fires, in hours."""
    from backend.core.ops.scheduled_tasks.registry import get_registry

    cron = next(task.cron for task in get_registry() if task.name == "backup_daily")
    fires = croniter(cron, datetime.now(timezone.utc))
    times = [fires.get_next(datetime) for _ in range(9)]
    return max((later - earlier).total_seconds() for earlier, later in zip(times, times[1:])) / 3600


@router.get("/dr-readiness", response_model=BackupDRReadinessResponse)
def get_dr_readiness(
    max_backup_age_hours: float | None = Query(default=None, gt=0, le=8760),
    _admin: AuthUser = Depends(require_system_admin),
) -> BackupDRReadinessResponse:
    """Return the disaster-recovery readiness posture for backups.

    A single call that inspects backup schedule configuration, the
    backup file inventory, and the most recent integrity-verification
    audit event.  No new work is triggered — this is a read-only probe.

    ``ready=false`` with a ``notes`` list tells the operator exactly
    what to fix.  Suitable for surfacing in the admin SLO dashboard or
    wiring into an external monitoring check.
    """
    notes: list[str] = []
    if max_backup_age_hours is None:
        max_backup_age_hours = _scheduled_backup_gap_hours() + _DUMP_ALLOWANCE_HOURS

    # --- DB reads: schedule config + last verify event in one session ---
    with get_session() as session:
        schedule_row = _load_global_schedule(session)
        last_verify = session.scalars(
            select(AuditLog)
            .where(AuditLog.event_type == "backup.verify")
            .order_by(col(AuditLog.created_at).desc())
            .limit(1)
        ).one_or_none()

    backup_enabled = (
        schedule_row.enabled if schedule_row is not None else settings.scheduled_backup_enabled
    )
    verify_enabled = settings.scheduled_backup_verify_enabled
    retention_count = schedule_row.retention_count if schedule_row is not None else 7

    if not backup_enabled:
        notes.append("Backup schedule is disabled — no automated backups will run.")
    if not verify_enabled:
        notes.append("Backup verification schedule is disabled — integrity is not being checked.")

    # --- backup file inventory ---
    backups = backup_ops.list_backups()
    backup_count = len(backups)

    if backup_count == 0:
        notes.append("No backup files found in the backup directory.")

    import backend.api.admin_backups as admin_backups_routes

    now = admin_backups_routes.datetime.now(timezone.utc)
    most_recent_backup_age_hours: float | None = None
    if backups:
        # Clamp to 0 in case of clock skew or a file with a future mtime.
        age_seconds = max(0.0, (now - backups[0].created_at).total_seconds())
        most_recent_backup_age_hours = round(age_seconds / 3600, 2)
        if most_recent_backup_age_hours > max_backup_age_hours:
            notes.append(
                f"Most recent backup is {most_recent_backup_age_hours:.1f}h old "
                f"(threshold: {max_backup_age_hours}h). Backup may have failed."
            )

    # --- last integrity verification result ---
    most_recent_verified_at: str | None = None
    most_recent_verify_passed: bool | None = None

    if last_verify is not None:
        most_recent_verified_at = last_verify.created_at.isoformat()
        most_recent_verify_passed = last_verify.outcome == "success"
        if not most_recent_verify_passed:
            notes.append(
                f"Most recent backup verification failed for {last_verify.target_id}. "
                f"Run POST /admin/backups/{last_verify.target_id}/verify to re-check."
            )
    else:
        notes.append(
            "No backup verification events found. "
            "Run POST /admin/backups/<filename>/verify to verify a backup."
        )

    # --- overall verdict ---
    ready = (
        backup_enabled
        and backup_count > 0
        and (
            most_recent_backup_age_hours is None
            or most_recent_backup_age_hours <= max_backup_age_hours
        )
        and most_recent_verify_passed is True
    )

    return BackupDRReadinessResponse(
        ready=ready,
        backup_schedule_enabled=backup_enabled,
        backup_verify_enabled=verify_enabled,
        backup_count=backup_count,
        most_recent_backup_age_hours=most_recent_backup_age_hours,
        most_recent_verified_at=most_recent_verified_at,
        most_recent_verify_passed=most_recent_verify_passed,
        retention_count=retention_count,
        notes=notes,
    )


def _validate_cron(expr: str) -> None:
    """Reject obviously-malformed cron expressions (5-field check).

    Full semantic validation (valid ranges per field) is deferred to
    the scheduler library.  This gate catches the most common operator
    typos — a 4-field or 6-field expression — before they reach the DB.
    """
    parts = expr.strip().split()
    if len(parts) != 5:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"cron must have exactly 5 space-separated fields, got {len(parts)}",
        )


__all__ = ["router"]
