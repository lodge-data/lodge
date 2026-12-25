"""Admin API for rebuilding a lost project catalog from surviving artifacts."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.exc import IntegrityError
from sqlmodel import col, select

from backend.api.auth import require_system_admin
from backend.api.deps import get_session, parse_actor
from backend.core.auth.base import AuthUser
from backend.core.ops.audit_log import record_event
from backend.core.ops.project_artifact_recovery import ProjectArtifactRecoveryManifest
from backend.models.access.users import User
from backend.models.base import utcnow
from backend.models.operations.project_artifact_recoveries import (
    STATUS_CANCELLED,
    STATUS_CANCELLING,
    STATUS_FAILED,
    STATUS_QUEUED,
    STATUS_RUNNING,
    TERMINAL_STATUSES,
    ProjectArtifactRecovery,
    ProjectArtifactRecoveryRead,
)

router = APIRouter(prefix="/project-artifact-recoveries", tags=["admin", "dr"])
_ACTIVE_RECOVERY_INDEX = "uq_project_artifact_recoveries_one_active_per_project"


class ProjectArtifactRecoveryDetail(ProjectArtifactRecoveryRead):
    manifest: dict


def _visible(row: ProjectArtifactRecovery, user: AuthUser) -> bool:
    return user.tenant_id is None or row.tenant_id in (None, user.tenant_id)


def _get_visible(recovery_id: uuid.UUID, user: AuthUser) -> ProjectArtifactRecovery:
    with get_session() as session:
        row = session.get(ProjectArtifactRecovery, recovery_id)
        if row is None or not _visible(row, user):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="recovery not found")
        session.expunge(row)
        return row


@router.post("", response_model=ProjectArtifactRecoveryDetail, status_code=status.HTTP_202_ACCEPTED)
def enqueue_project_artifact_recovery(
    body: ProjectArtifactRecoveryManifest,
    request: Request,
    admin: AuthUser = Depends(require_system_admin),
) -> ProjectArtifactRecoveryDetail:
    actor_id = parse_actor(admin)
    with get_session() as session:
        owner_id = body.project.owner_id or actor_id
        owner = session.get(User, owner_id)
        if owner is None or not owner.is_active or owner.tenant_id != body.project.tenant_id:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="recovered project owner must be active and belong to the target tenant",
            )
        active = session.scalars(
            select(ProjectArtifactRecovery).where(
                ProjectArtifactRecovery.target_project_id == body.project.id,
                col(ProjectArtifactRecovery.status).in_(
                    [STATUS_QUEUED, STATUS_RUNNING, STATUS_CANCELLING]
                ),
            )
        ).first()
        if active is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"recovery {active.id} is already {active.status} for this project",
            )
        row = ProjectArtifactRecovery(
            tenant_id=body.project.tenant_id,
            target_project_id=body.project.id,
            requested_by=actor_id,
            status=STATUS_QUEUED,
            manifest=body.model_dump(mode="json"),
            progress={"phase": "queued", "completed": 0, "total": len(body.tables)},
        )
        session.add(row)
        try:
            session.flush()
        except IntegrityError as exc:
            session.rollback()
            constraint_name = getattr(getattr(exc.orig, "diag", None), "constraint_name", None)
            if constraint_name != _ACTIVE_RECOVERY_INDEX:
                raise
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="an active recovery already exists for this project",
            ) from exc
        record_event(
            session=session,
            event_type="dr.project_artifact_recovery.queued",
            actor=admin,
            target_type="project",
            target_id=str(body.project.id),
            ip_address=request.client.host if request.client else None,
            user_agent=request.headers.get("user-agent"),
            details={
                "recovery_id": str(row.id),
                "tables": len(body.tables),
                "files": len(body.files),
                "connectors": len(body.connectors),
            },
            required=True,
        )
        session.commit()
        session.refresh(row)
        response = ProjectArtifactRecoveryDetail.model_validate(row)
    try:
        from backend.workers.operations.project_artifact_recoveries import (
            run_project_artifact_recovery,
        )

        run_project_artifact_recovery.send(str(response.id))
    except Exception as exc:
        with get_session() as session:
            failed = session.get(ProjectArtifactRecovery, response.id)
            if failed is not None:
                failed.status = STATUS_FAILED
                failed.completed_at = utcnow()
                failed.error_text = (
                    "Could not enqueue recovery. Check the Dramatiq worker and Redis."
                )
                session.add(failed)
                session.commit()
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Could not enqueue recovery. Check the Dramatiq worker and Redis.",
        ) from exc
    return response


@router.get("", response_model=list[ProjectArtifactRecoveryRead])
def list_project_artifact_recoveries(
    admin: AuthUser = Depends(require_system_admin),
) -> list[ProjectArtifactRecoveryRead]:
    with get_session() as session:
        statement = select(ProjectArtifactRecovery).order_by(
            col(ProjectArtifactRecovery.created_at).desc()
        )
        if admin.tenant_id is not None:
            statement = statement.where(ProjectArtifactRecovery.tenant_id == admin.tenant_id)
        rows = session.scalars(statement.limit(100)).all()
        return [ProjectArtifactRecoveryRead.model_validate(row) for row in rows]


@router.get("/{recovery_id}", response_model=ProjectArtifactRecoveryDetail)
def get_project_artifact_recovery(
    recovery_id: uuid.UUID,
    admin: AuthUser = Depends(require_system_admin),
) -> ProjectArtifactRecoveryDetail:
    return ProjectArtifactRecoveryDetail.model_validate(_get_visible(recovery_id, admin))


@router.post("/{recovery_id}/cancel", response_model=ProjectArtifactRecoveryRead)
def cancel_project_artifact_recovery(
    recovery_id: uuid.UUID,
    request: Request,
    admin: AuthUser = Depends(require_system_admin),
) -> ProjectArtifactRecoveryRead:
    with get_session() as session:
        row = session.get(ProjectArtifactRecovery, recovery_id)
        if row is None or not _visible(row, admin):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="recovery not found")
        if row.status in TERMINAL_STATUSES:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"a {row.status} recovery cannot be cancelled",
            )
        row.cancel_requested = True
        if row.status == STATUS_QUEUED:
            row.status = STATUS_CANCELLED
            row.completed_at = utcnow()
            row.progress = {**row.progress, "phase": "cancelled"}
        else:
            row.status = STATUS_CANCELLING
        session.add(row)
        record_event(
            session=session,
            event_type="dr.project_artifact_recovery.cancel_requested",
            actor=admin,
            target_type="project",
            target_id=str(row.target_project_id),
            ip_address=request.client.host if request.client else None,
            user_agent=request.headers.get("user-agent"),
            details={"recovery_id": str(row.id)},
            required=True,
        )
        session.commit()
        session.refresh(row)
        return ProjectArtifactRecoveryRead.model_validate(row)


__all__ = ["router"]
