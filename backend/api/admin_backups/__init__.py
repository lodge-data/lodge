"""Admin endpoints for database backup management.

Create, list, download, upload, and verify backup files. Full database
restore remains CLI-only by design — see `backend/core/ops/backup.py`
and `docs/operations/operating.md` for the rationale.
"""

from __future__ import annotations

import asyncio
import datetime as _datetime
import logging
import uuid

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    HTTPException,
    Request,
    Response,
    UploadFile,
    status,
)
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field
from sqlmodel import select

import backend.core.ops.backup as backup_ops
from backend.api.admin_backups.restore import router as asset_restore_router
from backend.api.admin_backups.schedule import router as schedule_router
from backend.api.auth import require_system_admin
from backend.api.deps import get_session
from backend.core.auth.base import AuthUser
from backend.core.ops.audit_log import record_event
from backend.models.base import utcnow
from backend.models.operations.backup_runs import (
    SOURCE_MANUAL,
    STATUS_FAILURE,
    STATUS_RUNNING,
    STATUS_SUCCESS,
    BackupRun,
    BackupRunRead,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/admin/backups", tags=["admin", "backups"])
datetime = _datetime.datetime


class BackupResponse(BaseModel):
    filename: str
    size_bytes: int
    created_at: str


def _to_response(info: backup_ops.BackupInfo) -> BackupResponse:
    return BackupResponse(
        filename=info.filename,
        size_bytes=info.size_bytes,
        created_at=info.created_at.isoformat(),
    )


def _storage_unavailable(exc: OSError) -> HTTPException:
    logger.error(
        "Backup storage unavailable for store %s: %s",
        backup_ops.settings.backup_store,
        exc,
    )
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail=(
            "Backup storage is unavailable. Check LODGE_BACKUP_STORE and the "
            "matching local or S3 backup settings."
        ),
    )


def _truncate_error(value: str, limit: int = 8192) -> str:
    return value if len(value) <= limit else f"{value[:limit]}..."


def _actor_uuid(admin: AuthUser) -> uuid.UUID | None:
    try:
        return uuid.UUID(admin.user_id)
    except ValueError:
        return None


def _running_run() -> BackupRun | None:
    with get_session() as session:
        return session.exec(
            select(BackupRun)
            .where(BackupRun.status == STATUS_RUNNING)
            .order_by(BackupRun.started_at.desc())
        ).first()


def _mark_stale_runs() -> None:
    stale_before = utcnow() - _datetime.timedelta(
        seconds=backup_ops.settings.backup_timeout_seconds + 300
    )
    with get_session() as session:
        stale_runs = session.exec(
            select(BackupRun)
            .where(BackupRun.status == STATUS_RUNNING)
            .where(BackupRun.started_at < stale_before)
        ).all()
        for run in stale_runs:
            run.status = STATUS_FAILURE
            run.finished_at = utcnow()
            run.error_text = (
                "Backup run was marked failed because it exceeded the configured "
                "backup timeout and no worker completed it."
            )
            session.add(run)
        if stale_runs:
            session.commit()


def _run_manual_backup(
    *,
    run_id: uuid.UUID,
    actor_email: str | None,
    ip_address: str | None,
    user_agent: str | None,
) -> None:
    try:
        info = backup_ops.create_backup()
    except RuntimeError as exc:
        logger.error("Backup failed: %s", exc)
        with get_session() as session:
            run = session.get(BackupRun, run_id)
            if run is not None:
                run.status = STATUS_FAILURE
                run.finished_at = utcnow()
                run.error_text = _truncate_error(str(exc))
                session.add(run)
            record_event(
                session=session,
                event_type="backup.create",
                outcome="failure",
                actor_email=actor_email,
                target_type="backup",
                target_id=str(run_id),
                ip_address=ip_address,
                user_agent=user_agent,
                details={"error": str(exc), "run_id": str(run_id)},
            )
            session.commit()
        return
    except OSError as exc:
        logger.error("Backup storage unavailable during run %s: %s", run_id, exc)
        with get_session() as session:
            run = session.get(BackupRun, run_id)
            if run is not None:
                run.status = STATUS_FAILURE
                run.finished_at = utcnow()
                run.error_text = _truncate_error(
                    "Backup storage is unavailable. Check LODGE_BACKUP_STORE and "
                    "the matching local or S3 backup settings."
                )
                session.add(run)
            record_event(
                session=session,
                event_type="backup.create",
                outcome="failure",
                actor_email=actor_email,
                target_type="backup",
                target_id=str(run_id),
                ip_address=ip_address,
                user_agent=user_agent,
                details={"error": str(exc), "run_id": str(run_id)},
            )
            session.commit()
        return

    logger.info("Backup created: %s (%d bytes)", info.filename, info.size_bytes)
    with get_session() as session:
        run = session.get(BackupRun, run_id)
        if run is not None:
            run.status = STATUS_SUCCESS
            run.finished_at = utcnow()
            run.filename = info.filename
            run.size_bytes = info.size_bytes
            session.add(run)
        record_event(
            session=session,
            event_type="backup.create",
            actor_email=actor_email,
            target_type="backup",
            target_id=info.filename,
            ip_address=ip_address,
            user_agent=user_agent,
            details={"size_bytes": info.size_bytes, "run_id": str(run_id)},
        )
        session.commit()


@router.get("", response_model=list[BackupResponse])
def list_backups(
    _admin: AuthUser = Depends(require_system_admin),
) -> list[BackupResponse]:
    """List all backup files in the configured backup directory."""
    try:
        return [_to_response(info) for info in backup_ops.list_backups()]
    except OSError as exc:
        raise _storage_unavailable(exc) from exc


@router.get("/runs/current", response_model=BackupRunRead | None)
def current_backup_run(
    _admin: AuthUser = Depends(require_system_admin),
) -> BackupRunRead | None:
    """Return the current running backup, or the latest run if none is running."""
    _mark_stale_runs()
    with get_session() as session:
        run = session.exec(select(BackupRun).order_by(BackupRun.started_at.desc())).first()
        if run is None:
            return None
        return BackupRunRead.model_validate(run)


@router.post("", response_model=BackupRunRead, status_code=status.HTTP_202_ACCEPTED)
def create_backup(
    background_tasks: BackgroundTasks,
    request: Request,
    _admin: AuthUser = Depends(require_system_admin),
) -> BackupRunRead:
    """Start a new `pg_dump` snapshot backup run.

    The dump/upload runs after the HTTP response and is tracked in
    ``backup_runs`` so operators can leave and return to the page without
    losing status.
    """
    _mark_stale_runs()
    existing = _running_run()
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A snapshot backup is already running.",
        )
    ip = request.client.host if request.client else None
    ua = request.headers.get("user-agent")
    with get_session() as session:
        actor_user_id = _actor_uuid(_admin)
        run = BackupRun(
            status=STATUS_RUNNING,
            actor_user_id=actor_user_id,
            source=SOURCE_MANUAL,
        )
        session.add(run)
        session.commit()
        session.refresh(run)
        response = BackupRunRead.model_validate(run)
    background_tasks.add_task(
        _run_manual_backup,
        run_id=response.id,
        actor_email=_admin.email,
        ip_address=ip,
        user_agent=ua,
    )
    return response


@router.get("/{filename}/download")
async def download_backup(
    filename: str,
    request: Request,
    _admin: AuthUser = Depends(require_system_admin),
) -> Response:
    """Audit the administrative disclosure before returning any dump bytes."""
    local = backup_ops.settings.backup_store.strip().lower() == "local"
    try:
        if local:
            path = backup_ops.get_backup_path(filename)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except OSError as exc:
        raise _storage_unavailable(exc) from exc
    with get_session() as session:
        record_event(
            session=session,
            event_type="backup.download",
            actor=_admin,
            target_type="backup",
            target_id=filename,
            ip_address=request.client.host if request.client else None,
            user_agent=request.headers.get("user-agent"),
            required=True,
        )
    if local:
        return FileResponse(path=path, filename=filename, media_type="application/octet-stream")
    try:
        chunks = await run_in_threadpool(backup_ops.open_backup_stream, filename)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except OSError as exc:
        raise _storage_unavailable(exc) from exc
    return StreamingResponse(
        chunks,
        media_type="application/octet-stream",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/upload", response_model=BackupResponse, status_code=status.HTTP_201_CREATED)
async def upload_backup(
    file: UploadFile,
    request: Request,
    _admin: AuthUser = Depends(require_system_admin),
) -> BackupResponse:
    """Accept an uploaded backup file and store it in the backup directory.

    Use case: operator wants to bring a backup in from off-site storage so
    they can run `scripts/dr/restore.sh` against it on the host. The file is
    NOT restored automatically.
    """
    filename = (file.filename or "").strip()
    contents = await file.read()
    try:
        info = backup_ops.save_uploaded_backup(filename, contents)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except OSError as exc:
        raise _storage_unavailable(exc) from exc
    logger.info("Backup uploaded: %s (%d bytes)", info.filename, info.size_bytes)
    with get_session() as session:
        record_event(
            session=session,
            event_type="backup.upload",
            actor=_admin,
            target_type="backup",
            target_id=info.filename,
            ip_address=request.client.host if request.client else None,
            user_agent=request.headers.get("user-agent"),
            details={"size_bytes": info.size_bytes},
        )
    return _to_response(info)


@router.delete("/{filename}", status_code=status.HTTP_204_NO_CONTENT)
def delete_backup(
    filename: str,
    request: Request,
    _admin: AuthUser = Depends(require_system_admin),
) -> None:
    """Delete a backup file after validating the filename."""
    try:
        backup_ops.delete_backup(filename)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except OSError as exc:
        raise _storage_unavailable(exc) from exc
    logger.info("Backup deleted: %s", filename)
    with get_session() as session:
        record_event(
            session=session,
            event_type="backup.delete",
            actor=_admin,
            target_type="backup",
            target_id=filename,
            ip_address=request.client.host if request.client else None,
            user_agent=request.headers.get("user-agent"),
        )


class BackupVerifyResponse(BaseModel):
    filename: str
    valid: bool
    object_count: int | None = Field(default=None)
    error: str | None = Field(default=None)
    verified_at: str


@router.post("/{filename}/verify", response_model=BackupVerifyResponse)
async def verify_backup(
    filename: str,
    request: Request,
    _admin: AuthUser = Depends(require_system_admin),
) -> BackupVerifyResponse:
    """Run ``pg_restore --list`` on a backup file to verify it is intact.

    This does NOT restore the database — it only reads the dump's table of
    contents to confirm the file is a valid custom-format pg_dump that can
    be restored at a later time.

    Returns ``valid=true`` with an ``object_count`` on success; ``valid=false``
    with a human-readable ``error`` on failure or corruption.
    """
    # Run in a threadpool — subprocess.run blocks the event loop for up to
    # the 30s pg_restore timeout if the file is corrupt or stalled.
    try:
        loop = asyncio.get_running_loop()
        result = await loop.run_in_executor(None, backup_ops.verify_backup, filename)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc

    with get_session() as session:
        record_event(
            session=session,
            event_type="backup.verify",
            outcome="success" if result.valid else "failure",
            actor=_admin,
            target_type="backup",
            target_id=filename,
            ip_address=request.client.host if request.client else None,
            user_agent=request.headers.get("user-agent"),
            details={
                "valid": result.valid,
                "object_count": result.object_count,
                **({"error": result.error} if result.error else {}),
            },
        )

    return BackupVerifyResponse(
        filename=result.filename,
        valid=result.valid,
        object_count=result.object_count,
        error=result.error,
        verified_at=result.verified_at.isoformat(),
    )


router.include_router(schedule_router)
router.include_router(asset_restore_router)
