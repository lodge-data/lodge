"""Governed runtime library and default-selection routes."""

from __future__ import annotations

import uuid
from typing import NoReturn

from fastapi import APIRouter, Depends, HTTPException

from backend.api.auth import get_current_user
from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import get_session, parse_actor, verify_project_capability
from backend.api.modeling.errors import ModelingRoute
from backend.api.modeling.routes import _model_or_404
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import get_tenant_id
from backend.models.projects.projects import Project
from backend.modules.events import build_domain_event, publish_and_persist
from backend.modules.modeling.runtime_catalog import read_runtime_catalog
from backend.modules.modeling.runtime_contracts import (
    ModelRuntimeCatalogRead,
    ModelRuntimeDefaultsRead,
    ModelRuntimeDefaultsWrite,
    TenantModelRuntimeDefaultsWrite,
)
from backend.modules.modeling.runtime_resolution import RuntimeCatalogError, set_runtime_defaults

router = APIRouter(tags=["models"], route_class=ModelingRoute)
admin_router = APIRouter(
    prefix="/admin/model-runtimes", tags=["model-runtimes"], route_class=ModelingRoute
)


def _raise_runtime_error(exc: RuntimeCatalogError) -> NoReturn:
    raise HTTPException(
        status_code=exc.status_code,
        detail={"code": exc.code, "message": exc.message},
    ) from exc


@router.get("/models/{model_id}/runtimes", response_model=ModelRuntimeCatalogRead)
def get_model_runtime_catalog(
    model_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> ModelRuntimeCatalogRead:
    with get_session() as session:
        model = _model_or_404(session, model_id, user, "model.read")
        return read_runtime_catalog(session, model=model)


@router.put(
    "/projects/{project_id}/model-runtime-defaults",
    response_model=ModelRuntimeDefaultsRead,
)
def update_project_model_runtime_defaults(
    project_id: uuid.UUID,
    body: ModelRuntimeDefaultsWrite,
    user: AuthUser = Depends(get_current_user),
) -> ModelRuntimeDefaultsRead:
    actor_id = parse_actor(user)
    with get_session() as session:
        verify_project_capability(session, project_id, user, "model.write")
        project = session.get(Project, project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="Project not found")
        if body.model_id is not None:
            model = _model_or_404(session, body.model_id, user, "model.write")
            if model.project_id != project.id:
                raise HTTPException(status_code=404, detail="Model not found")
        try:
            set_runtime_defaults(
                session,
                tenant_id=project.tenant_id,
                project_id=project.id,
                model_id=body.model_id,
                compute_profile_id=body.compute_profile_id,
                serving_profile_id=body.serving_profile_id,
                actor_id=actor_id,
            )
        except RuntimeCatalogError as exc:
            _raise_runtime_error(exc)
        publish_and_persist(
            session,
            build_domain_event(
                "model.runtime_defaults.updated",
                actor_id=actor_id,
                asset_kind="model" if body.model_id else "project",
                asset_id=body.model_id or project.id,
                project_id=project.id,
                tenant_id=project.tenant_id,
                payload={
                    "scope": "model" if body.model_id else "project",
                    "compute_profile_id": str(body.compute_profile_id)
                    if body.compute_profile_id
                    else None,
                    "serving_profile_id": str(body.serving_profile_id)
                    if body.serving_profile_id
                    else None,
                },
            ),
        )
        session.commit()
        return ModelRuntimeDefaultsRead(
            compute_profile_id=body.compute_profile_id,
            compute_scope="model"
            if body.model_id and body.compute_profile_id
            else "project"
            if body.compute_profile_id
            else None,
            serving_profile_id=body.serving_profile_id,
            serving_scope="model"
            if body.model_id and body.serving_profile_id
            else "project"
            if body.serving_profile_id
            else None,
        )


@admin_router.put("/defaults", response_model=ModelRuntimeDefaultsRead)
def update_tenant_model_runtime_defaults(
    body: TenantModelRuntimeDefaultsWrite,
    user: AuthUser = Depends(require_tenant_capability("tenant.model_compute.manage")),
) -> ModelRuntimeDefaultsRead:
    actor_id = parse_actor(user)
    tenant_id = get_tenant_id() or user.tenant_id
    with get_session() as session:
        try:
            set_runtime_defaults(
                session,
                tenant_id=tenant_id,
                project_id=None,
                model_id=None,
                compute_profile_id=body.compute_profile_id,
                serving_profile_id=body.serving_profile_id,
                actor_id=actor_id,
            )
        except RuntimeCatalogError as exc:
            _raise_runtime_error(exc)
        session.commit()
        return ModelRuntimeDefaultsRead(
            compute_profile_id=body.compute_profile_id,
            compute_scope="tenant" if body.compute_profile_id else None,
            serving_profile_id=body.serving_profile_id,
            serving_scope="tenant" if body.serving_profile_id else None,
        )


__all__ = ["admin_router", "router"]
