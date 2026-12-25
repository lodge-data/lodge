"""Tenant administration of model compute profiles and budget policies."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.exc import IntegrityError
from sqlmodel import col, select

from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import get_session, parse_actor
from backend.api.modeling.errors import ModelingRoute
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import get_tenant_id
from backend.models.modeling.lifecycle import ModelComputePolicy, ModelComputeProfile
from backend.models.projects.projects import Project
from backend.modules.modeling.contracts import (
    ModelComputePolicyRead,
    ModelComputePolicyUpsert,
    ModelComputeProfileCreate,
    ModelComputeProfileRead,
)

admin_router = APIRouter(
    prefix="/admin/model-compute", tags=["model-compute"], route_class=ModelingRoute
)


def _admin_tenant_id(user: AuthUser) -> uuid.UUID | None:
    return get_tenant_id() or user.tenant_id


@admin_router.post(
    "/profiles",
    response_model=ModelComputeProfileRead,
    status_code=status.HTTP_201_CREATED,
)
def create_compute_profile(
    body: ModelComputeProfileCreate,
    user: AuthUser = Depends(require_tenant_capability("tenant.model_compute.manage")),
) -> ModelComputeProfileRead:
    actor_id = parse_actor(user)
    tenant_id = _admin_tenant_id(user)
    with get_session() as session:
        profile = ModelComputeProfile(
            tenant_id=tenant_id,
            created_by=actor_id,
            **body.model_dump(),
        )
        session.add(profile)
        try:
            session.commit()
        except IntegrityError:
            session.rollback()
            raise HTTPException(
                status_code=409, detail="Compute profile name already exists"
            ) from None
        session.refresh(profile)
        return ModelComputeProfileRead.model_validate(profile)


@admin_router.get("/profiles", response_model=list[ModelComputeProfileRead])
def list_compute_profiles(
    include_disabled: bool = Query(default=False),
    user: AuthUser = Depends(require_tenant_capability("tenant.model_compute.manage")),
) -> list[ModelComputeProfileRead]:
    tenant_id = _admin_tenant_id(user)
    with get_session() as session:
        query = select(ModelComputeProfile).where(ModelComputeProfile.tenant_id == tenant_id)
        if not include_disabled:
            query = query.where(ModelComputeProfile.enabled)
        rows = session.exec(query.order_by(col(ModelComputeProfile.name))).all()
        return [ModelComputeProfileRead.model_validate(row) for row in rows]


@admin_router.put("/policies", response_model=ModelComputePolicyRead)
def upsert_compute_policy(
    body: ModelComputePolicyUpsert,
    user: AuthUser = Depends(require_tenant_capability("tenant.model_compute.manage")),
) -> ModelComputePolicyRead:
    actor_id = parse_actor(user)
    tenant_id = _admin_tenant_id(user)
    with get_session() as session:
        profiles = session.exec(
            select(ModelComputeProfile).where(
                ModelComputeProfile.tenant_id == tenant_id,
                col(ModelComputeProfile.id).in_(body.allowed_profile_ids),
            )
        ).all()
        if {row.id for row in profiles} != set(body.allowed_profile_ids):
            raise HTTPException(
                status_code=422, detail="Policy references an unknown compute profile"
            )
        allowed_regions = set(body.allowed_regions)
        if any(profile.region.lower() not in allowed_regions for profile in profiles):
            raise HTTPException(
                status_code=422,
                detail="Every allowed profile region must be listed in allowed_regions",
            )
        if body.project_id is not None:
            project = session.get(Project, body.project_id)
            if project is None or project.tenant_id != tenant_id:
                raise HTTPException(status_code=404, detail="Project not found")
        existing = session.exec(
            select(ModelComputePolicy).where(
                ModelComputePolicy.tenant_id == tenant_id,
                ModelComputePolicy.project_id == body.project_id,
            )
        ).one_or_none()
        values = body.model_dump()
        values["allowed_profile_ids"] = [str(value) for value in body.allowed_profile_ids]
        if existing is None:
            existing = ModelComputePolicy(
                tenant_id=tenant_id,
                updated_by=actor_id,
                **values,
            )
        else:
            for key, value in values.items():
                setattr(existing, key, value)
            existing.updated_by = actor_id
            existing.enabled = True
        session.add(existing)
        session.commit()
        session.refresh(existing)
        return ModelComputePolicyRead.model_validate(existing)


@admin_router.get("/policies", response_model=list[ModelComputePolicyRead])
def list_compute_policies(
    user: AuthUser = Depends(require_tenant_capability("tenant.model_compute.manage")),
) -> list[ModelComputePolicyRead]:
    tenant_id = _admin_tenant_id(user)
    with get_session() as session:
        rows = session.exec(
            select(ModelComputePolicy)
            .where(ModelComputePolicy.tenant_id == tenant_id)
            .order_by(col(ModelComputePolicy.project_id))
        ).all()
        return [ModelComputePolicyRead.model_validate(row) for row in rows]
