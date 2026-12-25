"""Admin endpoints for disaster-recovery readiness.

- ``GET /admin/dr/readiness`` — the cluster-side PITR configuration
  probe.
- The ``/admin/dr/walg/...`` family wraps the WAL-G base-backup
  runner.
- The ``/admin/dr/restore-drills/...`` endpoints surface the drill
  history written by the restore-drill CLI.
- ``GET /admin/dr/object-storage/readiness`` covers the bucket-side
  durability gates (versioning / replication / lifecycle / default
  encryption).

The endpoints are admin-only because the responses include cluster
configuration + binary-version info that should not be visible to
ordinary tenants. Every state-changing call lands in the audit log.
"""

from __future__ import annotations

import asyncio
import uuid
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel

import backend.core.ops.pitr as pitr_ops
import backend.core.ops.pitr_drill as pitr_drill_ops
from backend.api.admin_dr.asset_restore import router as asset_restore_router
from backend.api.admin_dr.object_storage_drills import router as object_storage_drills_router
from backend.api.admin_dr.project_artifact_recoveries import (
    router as project_artifact_recoveries_router,
)
from backend.api.admin_dr.walg import router as walg_router
from backend.api.auth import require_system_admin
from backend.api.deps import get_session
from backend.config import settings
from backend.core.auth.base import AuthUser
from backend.core.ops.audit_log import record_event
from backend.models.base import utcnow
from backend.models.operations.pitr_restore_drills import (
    SOURCE_MANUAL,
    STATUS_CANCELLED,
    STATUS_FAILURE,
    STATUS_QUEUED,
    STATUS_RUNNING,
    PitrRestoreDrill,
    PitrRestoreDrillRead,
)
from backend.modules.object_storage.readiness import (
    ObjectStorageReadiness,
    evaluate_object_storage_readiness,
)

router = APIRouter(prefix="/admin/dr", tags=["admin", "dr"])
router.include_router(asset_restore_router)
router.include_router(object_storage_drills_router)
router.include_router(project_artifact_recoveries_router)
router.include_router(walg_router)


class GateResponse(BaseModel):
    name: str
    status: str  # "ok" | "warning" | "failed"
    value: Optional[str]
    message: str


class DrReadinessResponse(BaseModel):
    ready: bool
    checked_at: str
    postgres_version: Optional[str]
    archive_destination: Optional[str]
    gates: list[GateResponse]


def _to_response(report: pitr_ops.PitrReadiness) -> DrReadinessResponse:
    return DrReadinessResponse(
        ready=report.ready,
        checked_at=report.checked_at.isoformat(),
        postgres_version=report.postgres_version,
        archive_destination=report.archive_destination,
        gates=[
            GateResponse(
                name=g.name,
                status=g.status,
                value=g.value,
                message=g.message,
            )
            for g in report.gates
        ],
    )


@router.get("/readiness", response_model=DrReadinessResponse)
def get_dr_readiness(
    request: Request,
    _admin: AuthUser = Depends(require_system_admin),
) -> DrReadinessResponse:
    """Probe the cluster for PITR preconditions and return per-gate status.

    Read-only. Audit event ``dr.readiness.probe`` is written so the
    operator-side audit trail records who ran the check during an
    investigation.
    """
    with get_session() as session:
        report = pitr_ops.evaluate_pitr_readiness(session)

        failed_gates = [g.name for g in report.gates if g.status == pitr_ops.STATUS_FAILED]
        # The probe operation itself always succeeds — the *finding*
        # (ready vs. not) is conveyed via details.ready, mirroring the
        # convention used elsewhere (e.g. backup.verify reports the
        # observed validity in details, not in outcome).
        record_event(
            session=session,
            event_type="dr.readiness.probe",
            actor=_admin,
            target_type="dr_readiness",
            ip_address=request.client.host if request.client else None,
            user_agent=request.headers.get("user-agent"),
            details={
                "ready": report.ready,
                "archive_destination": report.archive_destination,
                "failed_gates": failed_gates,
            },
        )

    return _to_response(report)


# ---------------------------------------------------------------------------
# PITR restore drills
# ---------------------------------------------------------------------------


class PitrRestoreDrillsResponse(BaseModel):
    drills: list[PitrRestoreDrillRead]


class PitrRestoreDrillTriggerResponse(BaseModel):
    started: bool
    message: str
    drill: PitrRestoreDrillRead


class PitrRestoreDrillCancelResponse(BaseModel):
    cancelled: bool
    message: str
    drill: PitrRestoreDrillRead


@router.get("/restore-drills", response_model=PitrRestoreDrillsResponse)
def list_pitr_restore_drills(
    _admin: AuthUser = Depends(require_system_admin),
) -> PitrRestoreDrillsResponse:
    """Most-recent-first listing of PITR restore drills.

    Read-only. The drill rows themselves are written by the
    ``backend.scripts.ops.pitr_restore_drill`` CLI invoked from the
    operator's host cron; Lodge's contribution here is exposing
    that history for the DR dashboard to render.
    """
    with get_session() as session:
        rows = pitr_drill_ops.list_drills(session, limit=50)
        return PitrRestoreDrillsResponse(
            drills=[PitrRestoreDrillRead.model_validate(r) for r in rows],
        )


def _running_pitr_drill() -> PitrRestoreDrill | None:
    with get_session() as session:
        rows = pitr_drill_ops.list_drills(session, limit=10)
        return next(
            (row for row in rows if row.status in (STATUS_QUEUED, STATUS_RUNNING)),
            None,
        )


def _actor_uuid(admin: AuthUser) -> uuid.UUID | None:
    try:
        return uuid.UUID(admin.user_id)
    except ValueError:
        return None


def _enqueue_pitr_drill(
    *,
    drill_id: uuid.UUID,
    command: str,
    actor_email: str | None,
    ip_address: str | None,
    user_agent: str | None,
) -> None:
    from backend.workers.operations.dr_drills import run_pitr_restore_drill

    run_pitr_restore_drill.send(
        str(drill_id),
        command,
        actor_email,
        ip_address,
        user_agent,
    )


def _mark_pitr_enqueue_failure(drill_id: uuid.UUID, message: str) -> None:
    with get_session() as session:
        row = session.get(PitrRestoreDrill, drill_id)
        if row is not None and row.status == STATUS_QUEUED:
            row.status = STATUS_FAILURE
            row.finished_at = utcnow()
            row.error_text = message[:8192]
            session.add(row)
            session.commit()


@router.post(
    "/restore-drills/run",
    response_model=PitrRestoreDrillTriggerResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def trigger_pitr_restore_drill(
    request: Request,
    _admin: AuthUser = Depends(require_system_admin),
) -> PitrRestoreDrillTriggerResponse:
    """Trigger the configured PITR restore-drill command.

    The command remains the source of truth because a real PITR drill
    must restore into an isolated database with host-specific Docker,
    network, and WAL-G context. The command is expected to invoke
    ``backend.scripts.ops.pitr_restore_drill`` or the bundled template so
    the resulting drill row appears in ``pitr_restore_drills``.
    """
    command = settings.pitr_drill_command.strip()
    if not command:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "PITR restore drill command is not configured. Set "
                "LODGE_PITR_DRILL_COMMAND to a host-safe command such as "
                "scripts/dr-pitr-drill.sh before triggering drills from the UI."
            ),
        )
    if _running_pitr_drill() is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A PITR restore drill is already running.",
        )
    ip = request.client.host if request.client else None
    ua = request.headers.get("user-agent")
    with get_session() as session:
        row = pitr_drill_ops.record_drill_start(
            session,
            actor_user_id=_actor_uuid(_admin),
            source=SOURCE_MANUAL,
            status=STATUS_QUEUED,
        )
        response_row = PitrRestoreDrillRead.model_validate(row)
        record_event(
            session=session,
            event_type="dr.pitr_restore_drill.command.start",
            actor=_admin,
            target_type="pitr_restore_drill",
            target_id=str(row.id),
            ip_address=ip,
            user_agent=ua,
            details={"command_configured": True},
        )
    try:
        _enqueue_pitr_drill(
            drill_id=response_row.id,
            command=command,
            actor_email=_admin.email,
            ip_address=ip,
            user_agent=ua,
        )
    except Exception as exc:  # noqa: BLE001
        _mark_pitr_enqueue_failure(
            response_row.id,
            "Could not enqueue PITR restore drill. Check Redis and the "
            "Dramatiq worker service.",
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "Could not enqueue PITR restore drill. Check Redis and the "
                "Dramatiq worker service."
            ),
        ) from exc
    return PitrRestoreDrillTriggerResponse(
        started=True,
        message="PITR restore drill queued.",
        drill=response_row,
    )


@router.post(
    "/restore-drills/{drill_id}/cancel",
    response_model=PitrRestoreDrillCancelResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def cancel_pitr_restore_drill(
    drill_id: uuid.UUID,
    request: Request,
    _admin: AuthUser = Depends(require_system_admin),
) -> PitrRestoreDrillCancelResponse:
    """Cancel a queued or running PITR restore drill.

    Queued drills will never be claimed. Running drills are marked cancelled
    immediately; the worker polls the row and terminates the configured drill
    command process group as soon as it observes the cancellation.
    """
    ip = request.client.host if request.client else None
    ua = request.headers.get("user-agent")
    with get_session() as session:
        existing = session.get(PitrRestoreDrill, drill_id)
        if existing is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="drill not found",
            )
        if existing.status not in (STATUS_QUEUED, STATUS_RUNNING):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Cannot cancel a {existing.status} PITR drill.",
            )
        previous_status = existing.status
        row = pitr_drill_ops.cancel_drill(
            session,
            drill_id,
            message="PITR restore drill cancelled by an administrator.",
        )
        if row is None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="PITR drill is no longer cancellable.",
            )
        response_row = PitrRestoreDrillRead.model_validate(row)
        record_event(
            session=session,
            event_type="dr.pitr_restore_drill.command.cancel",
            outcome=STATUS_CANCELLED,
            actor=_admin,
            target_type="pitr_restore_drill",
            target_id=str(row.id),
            ip_address=ip,
            user_agent=ua,
            details={"previous_status": previous_status},
        )
    return PitrRestoreDrillCancelResponse(
        cancelled=True,
        message="PITR restore drill cancelled.",
        drill=response_row,
    )


@router.get(
    "/restore-drills/{drill_id}",
    response_model=PitrRestoreDrillRead,
)
def get_pitr_restore_drill(
    drill_id: uuid.UUID,
    _admin: AuthUser = Depends(require_system_admin),
) -> PitrRestoreDrillRead:
    """Single drill detail. Used by the dashboard to expand a row
    into its observed alembic revision + per-table row counts +
    redacted failure summary."""
    with get_session() as session:
        row = session.get(PitrRestoreDrill, drill_id)
        if row is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="drill not found",
            )
        return PitrRestoreDrillRead.model_validate(row)


# ---------------------------------------------------------------------------
# Object-storage readiness
# ---------------------------------------------------------------------------


class ObjectStorageGateResponse(BaseModel):
    name: str
    status: str  # "ok" | "advisory" | "failed" | "not_applicable"
    value: Optional[str]
    message: str


class ObjectStorageReadinessResponse(BaseModel):
    ready: bool
    backend_type: str
    bucket: Optional[str]
    checked_at: str
    gates: list[ObjectStorageGateResponse]


def _to_object_storage_response(
    report: ObjectStorageReadiness,
) -> ObjectStorageReadinessResponse:
    return ObjectStorageReadinessResponse(
        ready=report.ready,
        backend_type=report.backend_type,
        bucket=report.bucket,
        checked_at=report.checked_at.isoformat(),
        gates=[
            ObjectStorageGateResponse(
                name=g.name,
                status=g.status,
                value=g.value,
                message=g.message,
            )
            for g in report.gates
        ],
    )


@router.get(
    "/object-storage/readiness",
    response_model=ObjectStorageReadinessResponse,
)
async def get_object_storage_readiness(
    _admin: AuthUser = Depends(require_system_admin),
) -> ObjectStorageReadinessResponse:
    """Probe the configured object-storage backend for the durability
    gates that matter under DR (versioning, replication, lifecycle,
    default encryption).

    Read-only — issues at most four ``s3:GetBucket*`` API calls. The
    local-FS backend reports every gate as ``not_applicable`` so
    operators see explicitly that S3-only concerns don't apply.

    Run inside a threadpool so a slow S3 doesn't block the event
    loop. The probe is hit on every dashboard render so total
    roundtrip should stay sub-second on a healthy bucket.
    """
    loop = asyncio.get_running_loop()
    report = await loop.run_in_executor(None, evaluate_object_storage_readiness)
    return _to_object_storage_response(report)


__all__ = ["router"]
