"""Admin DR routes for WAL-G base-backup operations."""

from __future__ import annotations

import asyncio
import uuid
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel

import backend.core.ops.wal_g as walg_ops
from backend.api.auth import require_system_admin
from backend.api.deps import get_session
from backend.config import settings
from backend.core.auth.base import AuthUser
from backend.core.ops.audit_log import record_event
from backend.models.operations.walg_base_backups import (
    SOURCE_MANUAL,
    WalgBaseBackupRead,
)

router = APIRouter(prefix="/walg")


class WalgStatusResponse(BaseModel):
    installed: bool
    version: Optional[str]
    binary_path: Optional[str]
    archive_destination: Optional[str]
    error: Optional[str]


class WalgBaseBackupsResponse(BaseModel):
    runs: list[WalgBaseBackupRead]
    # Raw passthrough from `wal-g backup-list --json`. Each entry is
    # a dict whose shape varies by wal-g version; the frontend reads
    # it as opaque key/value rows so we don't enforce a schema here.
    archive: list[dict]


class WalgPushTriggerResponse(BaseModel):
    run_id: str
    success: bool
    backup_name: Optional[str]
    size_bytes: Optional[int]
    duration_seconds: float
    error: Optional[str]


@router.get("/status", response_model=WalgStatusResponse)
async def get_walg_status(
    request: Request,
    _admin: AuthUser = Depends(require_system_admin),
) -> WalgStatusResponse:
    """Probe whether wal-g is callable and report version + destination.

    Cheap; safe to call on every page render. Does not write an
    audit event — the call is read-only and high-frequency, and a
    probe per page render would drown the audit stream.
    """
    # Run the subprocess in a threadpool so we don't block the event
    # loop on a hung wal-g binary.
    loop = asyncio.get_running_loop()
    status_obj = await loop.run_in_executor(None, walg_ops.get_status)
    return WalgStatusResponse(
        installed=status_obj.installed,
        version=status_obj.version,
        binary_path=status_obj.binary_path,
        archive_destination=status_obj.archive_destination,
        error=status_obj.error,
    )


@router.get("/base-backups", response_model=WalgBaseBackupsResponse)
async def list_walg_base_backups(
    _admin: AuthUser = Depends(require_system_admin),
) -> WalgBaseBackupsResponse:
    """List recorded base-backup runs alongside the WAL-G archive.

    The two sources are independent on purpose: the ``runs`` array
    is what Lodge has tracked (every trigger, including failures),
    the ``archive`` array is what currently exists in the configured
    S3/GCS prefix. They typically agree, but a manually-deleted
    archive entry will show up in ``runs`` only — that's signal,
    not noise.

    The DB-tracked listing and the wal-g subprocess run in parallel
    so a slow S3 doesn't make the operator wait on a query that
    Postgres could have answered in milliseconds.
    """

    def _read_runs() -> list[WalgBaseBackupRead]:
        with get_session() as session:
            rows = walg_ops.list_recorded_runs(session, limit=50)
            return [WalgBaseBackupRead.model_validate(r) for r in rows]

    runs, listing = await asyncio.gather(
        asyncio.to_thread(_read_runs),
        asyncio.to_thread(walg_ops.list_base_backups_remote),
    )
    return WalgBaseBackupsResponse(
        runs=runs,
        archive=listing.backups,  # type: ignore[arg-type]
    )


class WalgClearRunningResponse(BaseModel):
    cleared: int


@router.delete(
    "/base-backups/running",
    response_model=WalgClearRunningResponse,
)
def clear_running_walg_base_backup(
    request: Request,
    _admin: AuthUser = Depends(require_system_admin),
) -> WalgClearRunningResponse:
    """Force-clear any ``status='running'`` rows from the tracking table.

    Operator escape hatch: an api crash mid-push leaves the row in
    ``running`` forever, blocking every future trigger via
    ``has_running_backup``. This endpoint marks every such row as
    ``failure`` with an explanatory note and audits the action so
    the timeline shows who unblocked the queue.

    Does NOT abort a still-running wal-g subprocess — if one is
    genuinely in flight on the api container, it will finalize the
    row and override the cleared state. Use only after confirming
    no wal-g process is running.
    """
    with get_session() as session:
        cleared = walg_ops.clear_running_runs(session)
        record_event(
            session=session,
            event_type="walg.base_backup.cleared",
            actor=_admin,
            target_type="walg_base_backup",
            ip_address=request.client.host if request.client else None,
            user_agent=request.headers.get("user-agent"),
            details={"cleared_count": cleared},
        )
    return WalgClearRunningResponse(cleared=cleared)


@router.post(
    "/base-backups",
    response_model=WalgPushTriggerResponse,
    status_code=status.HTTP_201_CREATED,
)
async def trigger_walg_base_backup(
    request: Request,
    _admin: AuthUser = Depends(require_system_admin),
) -> WalgPushTriggerResponse:
    """Run ``wal-g backup-push`` synchronously and return the result.

    Synchronous because base-backups are infrequent (operator presses
    the button manually, or the scheduler invokes the same code path)
    and operators benefit from seeing success/failure on the same
    request rather than polling. The wrapper itself caps at
    ``_BACKUP_PUSH_TIMEOUT_S`` so a hung wal-g cannot block forever.

    Refuses to start while another run is still ``running`` — see
    ``has_running_backup`` for why.

    Audit events:
      - ``walg.base_backup.start`` — emitted before the wal-g call
      - ``walg.base_backup.complete`` — outcome=success|failure
    """
    ip = request.client.host if request.client else None
    ua = request.headers.get("user-agent")

    with get_session() as session:
        if walg_ops.has_running_backup(session):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    "another base-backup is already running; wait for it to "
                    "finish or clear the stale row from walg_base_backups"
                ),
            )

        record_event(
            session=session,
            event_type="walg.base_backup.start",
            actor=_admin,
            target_type="walg_base_backup",
            ip_address=ip,
            user_agent=ua,
            details={"source": SOURCE_MANUAL},
        )

    try:
        actor_uuid = uuid.UUID(_admin.user_id)
    except (ValueError, AttributeError):
        actor_uuid = None

    # Run the long subprocess in the threadpool so the event loop
    # stays responsive. The wrapper opens its own session for row
    # inserts; we don't pass `session` across the executor boundary.
    loop = asyncio.get_running_loop()

    def _run() -> tuple:
        with get_session() as run_session:
            return walg_ops.push_base_backup(
                run_session,
                actor_user_id=actor_uuid,
                source=SOURCE_MANUAL,
                pgdata_path=settings.walg_pgdata_path,
            )

    try:
        run_id, result = await loop.run_in_executor(None, _run)
    except RuntimeError as exc:
        # has_running_backup race — another request slipped in
        # between our check and the wrapper's. 409 is correct.
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc

    with get_session() as session:
        record_event(
            session=session,
            event_type="walg.base_backup.complete",
            outcome="success" if result.success else "failure",
            actor=_admin,
            target_type="walg_base_backup",
            target_id=str(run_id),
            ip_address=ip,
            user_agent=ua,
            details={
                "backup_name": result.backup_name,
                "size_bytes": result.size_bytes,
                "duration_seconds": result.duration_seconds,
                # error is already redacted by the wrapper; safe to log.
                **({"error": result.error} if result.error else {}),
            },
        )

    return WalgPushTriggerResponse(
        run_id=str(run_id),
        success=result.success,
        backup_name=result.backup_name,
        size_bytes=result.size_bytes,
        duration_seconds=result.duration_seconds,
        error=result.error,
    )


__all__ = [
    "WalgBaseBackupsResponse",
    "WalgClearRunningResponse",
    "WalgPushTriggerResponse",
    "WalgStatusResponse",
    "router",
]
