"""Read and cancel a model bundle job: a registration, draft start, or draft build."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends

from backend.api.auth import get_current_user
from backend.api.deps import get_session, parse_actor
from backend.api.modeling.errors import ModelingRoute
from backend.api.modeling.routes import _model_or_404, _raise_admission
from backend.core.auth.base import AuthUser
from backend.models.modeling.bundle_jobs import ModelBundleJob
from backend.modules.modeling import ModelAdmissionError
from backend.modules.modeling.bundle_jobs import (
    ModelBundleJobRead,
    bundle_job_or_404,
    bundle_job_read,
    cancel_bundle_job,
)

router = APIRouter(tags=["models"], route_class=ModelingRoute)


def _job(
    session, model_id: uuid.UUID, job_id: uuid.UUID, actor_id: uuid.UUID, *, lock: bool = False
) -> ModelBundleJob:
    try:
        return bundle_job_or_404(
            session, model_id=model_id, job_id=job_id, actor_id=actor_id, lock=lock
        )
    except ModelAdmissionError as exc:
        _raise_admission(exc)
        raise


@router.get("/models/{model_id}/bundle-jobs/{job_id}", response_model=ModelBundleJobRead)
def get_model_bundle_job(
    model_id: uuid.UUID,
    job_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> ModelBundleJobRead:
    """The state of a job the caller queued, with the version or revision it produced."""

    with get_session() as session:
        _model_or_404(session, model_id, user, "model.read")
        job = _job(session, model_id, job_id, parse_actor(user))
        return bundle_job_read(session, job)


@router.post("/models/{model_id}/bundle-jobs/{job_id}/cancel", response_model=ModelBundleJobRead)
def cancel_model_bundle_job(
    model_id: uuid.UUID,
    job_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> ModelBundleJobRead:
    """Stop a job the caller queued; a finished job is returned unchanged."""

    with get_session() as session:
        _model_or_404(session, model_id, user, "model.read")
        job = _job(session, model_id, job_id, parse_actor(user), lock=True)
        job = cancel_bundle_job(session, job)
        return bundle_job_read(session, job)


__all__ = ["router"]
