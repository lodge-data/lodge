"""Admin DR routes for object-storage restore drill history."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel
from sqlmodel import col, select

import backend.modules.object_storage.restore_drill as object_storage_drill
from backend.api.auth import require_system_admin
from backend.api.deps import get_session
from backend.core.auth.base import AuthUser
from backend.core.ops.audit_log import record_event
from backend.models.base import utcnow
from backend.models.operations.object_storage_restore_drills import (
    SOURCE_MANUAL,
    STATUS_CANCELLED,
    STATUS_FAILURE,
    STATUS_QUEUED,
    STATUS_RUNNING,
    ObjectStorageRestoreDrill,
    ObjectStorageRestoreDrillRead,
)

router = APIRouter(prefix="/object-storage")


class ObjectStorageRestoreDrillsResponse(BaseModel):
    drills: list[ObjectStorageRestoreDrillRead]


class ObjectStorageRestoreDrillCancelResponse(BaseModel):
    cancelled: bool
    message: str
    drill: ObjectStorageRestoreDrillRead


def _actor_uuid(admin: AuthUser) -> uuid.UUID | None:
    try:
        return uuid.UUID(admin.user_id)
    except ValueError:
        return None


def _running_drill() -> ObjectStorageRestoreDrill | None:
    with get_session() as session:
        return session.exec(
            select(ObjectStorageRestoreDrill)
            .where(col(ObjectStorageRestoreDrill.status).in_((STATUS_QUEUED, STATUS_RUNNING)))
            .order_by(col(ObjectStorageRestoreDrill.started_at).desc())
        ).first()


def _enqueue_object_storage_drill(
    *,
    drill_id: uuid.UUID,
    sample_size: int,
    actor_email: str | None,
    ip_address: str | None,
    user_agent: str | None,
) -> None:
    from backend.workers.operations.dr_drills import run_object_storage_restore_drill

    run_object_storage_restore_drill.send(
        str(drill_id),
        sample_size,
        actor_email,
        ip_address,
        user_agent,
    )


def _mark_enqueue_failure(drill_id: uuid.UUID, message: str) -> None:
    with get_session() as session:
        row = session.get(ObjectStorageRestoreDrill, drill_id)
        if row is not None and row.status == STATUS_QUEUED:
            row.status = STATUS_FAILURE
            row.finished_at = utcnow()
            row.error_text = message[:8192]
            session.add(row)
            session.commit()


@router.get(
    "/restore-drills",
    response_model=ObjectStorageRestoreDrillsResponse,
)
def list_object_storage_restore_drills(
    _admin: AuthUser = Depends(require_system_admin),
) -> ObjectStorageRestoreDrillsResponse:
    """Most-recent-first listing of object-storage restore drills."""
    with get_session() as session:
        rows = object_storage_drill.list_drills(session, limit=50)
        return ObjectStorageRestoreDrillsResponse(
            drills=[ObjectStorageRestoreDrillRead.model_validate(r) for r in rows],
        )


@router.post(
    "/restore-drills",
    response_model=ObjectStorageRestoreDrillRead,
    status_code=status.HTTP_202_ACCEPTED,
)
def trigger_object_storage_restore_drill(
    request: Request,
    sample_size: int = object_storage_drill.DEFAULT_SAMPLE_SIZE,
    _admin: AuthUser = Depends(require_system_admin),
) -> ObjectStorageRestoreDrillRead:
    """Start an object-storage restore drill and track it durably."""
    if _running_drill() is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An object-storage restore drill is already running.",
        )
    ip = request.client.host if request.client else None
    ua = request.headers.get("user-agent")
    with get_session() as session:
        try:
            row = object_storage_drill.record_drill_start(
                session,
                actor_user_id=_actor_uuid(_admin),
                source=SOURCE_MANUAL,
                status=STATUS_QUEUED,
            )
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=str(exc),
            ) from exc
        record_event(
            session=session,
            event_type="dr.object_storage_restore_drill.start",
            actor=_admin,
            target_type="object_storage_restore_drill",
            target_id=str(row.id),
            ip_address=ip,
            user_agent=ua,
            details={"sample_size": sample_size},
        )
        response = ObjectStorageRestoreDrillRead.model_validate(row)
    try:
        _enqueue_object_storage_drill(
            drill_id=response.id,
            sample_size=sample_size,
            actor_email=_admin.email,
            ip_address=ip,
            user_agent=ua,
        )
    except Exception as exc:  # noqa: BLE001
        _mark_enqueue_failure(
            response.id,
            "Could not enqueue object-storage restore drill. Check Redis and "
            "the Dramatiq worker service.",
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "Could not enqueue object-storage restore drill. Check Redis "
                "and the Dramatiq worker service."
            ),
        ) from exc
    return response


@router.post(
    "/restore-drills/{drill_id}/cancel",
    response_model=ObjectStorageRestoreDrillCancelResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def cancel_object_storage_restore_drill(
    drill_id: uuid.UUID,
    request: Request,
    _admin: AuthUser = Depends(require_system_admin),
) -> ObjectStorageRestoreDrillCancelResponse:
    ip = request.client.host if request.client else None
    ua = request.headers.get("user-agent")
    with get_session() as session:
        existing = session.get(ObjectStorageRestoreDrill, drill_id)
        if existing is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="drill not found",
            )
        if existing.status not in (STATUS_QUEUED, STATUS_RUNNING):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Cannot cancel a {existing.status} object-storage drill.",
            )
        previous_status = existing.status
        row = object_storage_drill.cancel_drill(session, drill_id)
        if row is None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Object-storage drill is no longer cancellable.",
            )
        response = ObjectStorageRestoreDrillRead.model_validate(row)
        record_event(
            session=session,
            event_type="dr.object_storage_restore_drill.cancel",
            outcome=STATUS_CANCELLED,
            actor=_admin,
            target_type="object_storage_restore_drill",
            target_id=str(row.id),
            ip_address=ip,
            user_agent=ua,
            details={"previous_status": previous_status},
        )
    return ObjectStorageRestoreDrillCancelResponse(
        cancelled=True,
        message="Object-storage restore drill cancelled.",
        drill=response,
    )


__all__ = ["ObjectStorageRestoreDrillsResponse", "router"]
