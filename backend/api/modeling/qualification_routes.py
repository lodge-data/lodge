"""System publisher control of durable model qualification; evaluation never publishes."""

import uuid

from fastapi import APIRouter, Depends, status

from backend.api.auth import require_system_admin
from backend.api.deps import get_session
from backend.api.modeling.errors import ModelingRoute
from backend.core.auth.base import AuthUser
from backend.core.ops.audit_log import record_event
from backend.models.modeling.qualification import ModelQualificationRead
from backend.modules.modeling.qualification_jobs import (
    ModelQualificationCreate,
    ModelQualificationRetry,
    cancel_qualification,
    enqueue_qualification,
    qualification_status,
    retry_qualification,
)
from backend.modules.modeling.qualification_runtime import dispatch_qualification

router = APIRouter(tags=["models"], route_class=ModelingRoute)


@router.post(
    "/admin/platform/model-qualifications",
    response_model=ModelQualificationRead,
    status_code=status.HTTP_202_ACCEPTED,
)
def create_model_qualification(
    body: ModelQualificationCreate, user: AuthUser = Depends(require_system_admin)
) -> ModelQualificationRead:
    with get_session() as session:
        result, dispatch = enqueue_qualification(session, body=body, actor=user)
        record_event(
            session=session,
            actor=user,
            event_type="model.qualification.requested",
            target_type="model_qualification",
            target_id=str(result.id),
            required=True,
        )
        session.commit()
    if dispatch:
        dispatch_qualification(run_id=result.id, project_branch_id=None)
    return result


@router.get("/admin/platform/model-qualifications/{job_id}", response_model=ModelQualificationRead)
def get_model_qualification(
    job_id: uuid.UUID, user: AuthUser = Depends(require_system_admin)
) -> ModelQualificationRead:
    with get_session() as session:
        return qualification_status(session, job_id, user)


@router.post(
    "/admin/platform/model-qualifications/{job_id}/cancel", response_model=ModelQualificationRead
)
def cancel_model_qualification(
    job_id: uuid.UUID, user: AuthUser = Depends(require_system_admin)
) -> ModelQualificationRead:
    with get_session() as session:
        result = cancel_qualification(session, job_id, user)
        record_event(
            session=session,
            actor=user,
            event_type="model.qualification.cancel_requested",
            target_type="model_qualification",
            target_id=str(result.id),
            required=True,
        )
        session.commit()
        return result


@router.post(
    "/admin/platform/model-qualifications/{job_id}/retry",
    response_model=ModelQualificationRead,
    status_code=status.HTTP_202_ACCEPTED,
)
def retry_model_qualification(
    job_id: uuid.UUID, body: ModelQualificationRetry, user: AuthUser = Depends(require_system_admin)
) -> ModelQualificationRead:
    with get_session() as session:
        result, dispatch = retry_qualification(session, job_id, body=body, actor=user)
        record_event(
            session=session,
            actor=user,
            event_type="model.qualification.retried",
            target_type="model_qualification",
            target_id=str(result.id),
            details={"retry_of": str(job_id)},
            required=True,
        )
        session.commit()
    if dispatch:
        dispatch_qualification(run_id=result.id, project_branch_id=None)
    return result
