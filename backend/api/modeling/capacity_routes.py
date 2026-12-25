"""Customer-visible model compute capacity without administrative secrets."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException

from backend.api.auth import get_current_user
from backend.api.deps import get_session, verify_project_capability
from backend.api.modeling.errors import ModelingRoute
from backend.core.auth.base import AuthUser
from backend.models.projects.projects import Project
from backend.modules.modeling.capacity import ComputeCapacityUnavailable, read_compute_capacity
from backend.modules.modeling.contracts import ModelComputeCapacityRead
from backend.modules.modeling.serving_capacity import (
    ServingCapacityUnavailable,
    read_serving_capacity,
)
from backend.modules.modeling.serving_contracts import ModelServingCapacityRead

router = APIRouter(tags=["models"], route_class=ModelingRoute)


@router.get(
    "/projects/{project_id}/model-compute-capacity",
    response_model=ModelComputeCapacityRead,
)
def get_project_model_compute_capacity(
    project_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> ModelComputeCapacityRead:
    with get_session() as session:
        verify_project_capability(session, project_id, user, "model.read")
        project = session.get(Project, project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="Project not found")
        try:
            return read_compute_capacity(
                session,
                tenant_id=project.tenant_id,
                project_id=project.id,
            )
        except ComputeCapacityUnavailable as exc:
            raise HTTPException(
                status_code=409,
                detail={"code": "model_compute_not_configured", "message": str(exc)},
            ) from exc


@router.get(
    "/projects/{project_id}/model-serving-capacity",
    response_model=ModelServingCapacityRead,
)
def get_project_model_serving_capacity(
    project_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> ModelServingCapacityRead:
    with get_session() as session:
        verify_project_capability(session, project_id, user, "model.read")
        project = session.get(Project, project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="Project not found")
        try:
            return read_serving_capacity(
                session,
                tenant_id=project.tenant_id,
                project_id=project.id,
            )
        except ServingCapacityUnavailable as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
