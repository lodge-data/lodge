"""Tenant-admin serving profiles and live inference policies."""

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
from backend.core.ops.audit_log import record_event
from backend.models.modeling.serving import ModelInferencePolicy, ModelServingProfile
from backend.models.projects.projects import Project
from backend.modules.modeling.serving_contracts import (
    ModelInferencePolicyRead,
    ModelInferencePolicyUpsert,
    ModelServingProfileCreate,
    ModelServingProfileRead,
)
from backend.modules.modeling.standard_setup import enable_standard_profiles

router = APIRouter(prefix="/admin/model-serving", tags=["model-serving"], route_class=ModelingRoute)


def _tenant_id(user: AuthUser) -> uuid.UUID | None:
    return get_tenant_id() or user.tenant_id


@router.post("/standard-models", response_model=ModelInferencePolicyRead)
def enable_standard_models(
    user: AuthUser = Depends(require_tenant_capability("tenant.model_compute.manage")),
) -> ModelInferencePolicyRead:
    with get_session() as session:
        policy, profiles = enable_standard_profiles(
            session, tenant_id=_tenant_id(user), actor_id=parse_actor(user)
        )
        record_event(
            session=session,
            actor=user,
            event_type="model.standard_profiles.enabled",
            target_type="model_inference_policy",
            target_id=str(policy.id),
            details={"profile_ids": [str(profile.id) for profile in profiles]},
            required=True,
        )
        session.commit()
        session.refresh(policy)
        return ModelInferencePolicyRead.model_validate(policy)


@router.post(
    "/profiles",
    response_model=ModelServingProfileRead,
    status_code=status.HTTP_201_CREATED,
)
def create_serving_profile(
    body: ModelServingProfileCreate,
    user: AuthUser = Depends(require_tenant_capability("tenant.model_compute.manage")),
) -> ModelServingProfileRead:
    with get_session() as session:
        profile = ModelServingProfile(
            tenant_id=_tenant_id(user),
            created_by=parse_actor(user),
            **body.model_dump(),
        )
        session.add(profile)
        try:
            session.commit()
        except IntegrityError:
            session.rollback()
            raise HTTPException(
                status_code=409,
                detail="Serving profile name already exists",
            ) from None
        session.refresh(profile)
        return ModelServingProfileRead.model_validate(profile)


@router.get("/profiles", response_model=list[ModelServingProfileRead])
def list_serving_profiles(
    include_disabled: bool = Query(default=False),
    user: AuthUser = Depends(require_tenant_capability("tenant.model_compute.manage")),
) -> list[ModelServingProfileRead]:
    with get_session() as session:
        query = select(ModelServingProfile).where(ModelServingProfile.tenant_id == _tenant_id(user))
        if not include_disabled:
            query = query.where(ModelServingProfile.enabled)
        profiles = session.exec(query.order_by(col(ModelServingProfile.name))).all()
        return [ModelServingProfileRead.model_validate(row) for row in profiles]


@router.put("/policies", response_model=ModelInferencePolicyRead)
def upsert_inference_policy(
    body: ModelInferencePolicyUpsert,
    user: AuthUser = Depends(require_tenant_capability("tenant.model_compute.manage")),
) -> ModelInferencePolicyRead:
    tenant_id = _tenant_id(user)
    actor_id = parse_actor(user)
    with get_session() as session:
        profiles = session.exec(
            select(ModelServingProfile).where(
                ModelServingProfile.tenant_id == tenant_id,
                col(ModelServingProfile.id).in_(body.allowed_profile_ids),
            )
        ).all()
        if {profile.id for profile in profiles} != set(body.allowed_profile_ids):
            raise HTTPException(
                status_code=422,
                detail="Policy references an unknown serving profile",
            )
        regions = set(body.allowed_regions)
        if any(profile.region.lower() not in regions for profile in profiles):
            raise HTTPException(
                status_code=422,
                detail="Every allowed serving profile region must be listed in allowed_regions",
            )
        if body.project_id is not None:
            project = session.get(Project, body.project_id)
            if project is None or project.tenant_id != tenant_id:
                raise HTTPException(status_code=404, detail="Project not found")
        policy = session.exec(
            select(ModelInferencePolicy).where(
                ModelInferencePolicy.tenant_id == tenant_id,
                ModelInferencePolicy.project_id == body.project_id,
            )
        ).one_or_none()
        values = body.model_dump()
        values["allowed_profile_ids"] = [str(value) for value in body.allowed_profile_ids]
        if policy is None:
            policy = ModelInferencePolicy(
                tenant_id=tenant_id,
                updated_by=actor_id,
                **values,
            )
        else:
            for key, value in values.items():
                setattr(policy, key, value)
            policy.updated_by = actor_id
            policy.enabled = True
        session.add(policy)
        session.commit()
        session.refresh(policy)
        return ModelInferencePolicyRead.model_validate(policy)


@router.get("/policies", response_model=list[ModelInferencePolicyRead])
def list_inference_policies(
    user: AuthUser = Depends(require_tenant_capability("tenant.model_compute.manage")),
) -> list[ModelInferencePolicyRead]:
    with get_session() as session:
        policies = session.exec(
            select(ModelInferencePolicy)
            .where(ModelInferencePolicy.tenant_id == _tenant_id(user))
            .order_by(col(ModelInferencePolicy.project_id))
        ).all()
        return [ModelInferencePolicyRead.model_validate(row) for row in policies]
