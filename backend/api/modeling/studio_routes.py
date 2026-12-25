"""Project Model Studio configuration routes."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException
from sqlmodel import select

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    parse_actor,
    verify_project_export_controls,
    verify_project_irb_active,
)
from backend.api.modeling.errors import ModelingRoute
from backend.api.modeling.routes import _model_or_404
from backend.core.agent.authorized_tools import agent_principal
from backend.core.auth.base import AuthUser
from backend.core.authz.memo import invalidate_project_authz
from backend.models.modeling.lifecycle import ModelAsset
from backend.modules.events import build_domain_event, publish_and_persist
from backend.modules.modeling.card_contracts import ModelAssetUpdate
from backend.modules.modeling.contracts import ModelAssetRead

router = APIRouter(tags=["models"], route_class=ModelingRoute)


@router.patch("/models/{model_id}", response_model=ModelAssetRead)
def update_model_asset(
    model_id: uuid.UUID,
    body: ModelAssetUpdate,
    user: AuthUser = Depends(get_current_user),
) -> ModelAssetRead:
    actor_id = parse_actor(user)
    with get_session() as session:
        model = _model_or_404(session, model_id, user, "model.write")
        locked_id = session.exec(
            select(ModelAsset.id).where(ModelAsset.id == model.id).with_for_update()
        ).one_or_none()
        session.expire_all()
        invalidate_project_authz()
        user = agent_principal(session, None, user)
        if user.user_id != str(actor_id):
            raise HTTPException(status_code=404, detail="Model not found")
        if user.force_password_change:
            raise HTTPException(
                status_code=403, detail="Change your password before editing models"
            )
        model = _model_or_404(session, model_id, user, "model.write")
        verify_project_irb_active(
            session,
            model.project_id,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        verify_project_export_controls(
            session,
            model.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        if locked_id != model.id or body.expected_config_version not in (
            None,
            model.config_version,
        ):
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "model_configuration_conflict",
                    "message": "Model configuration changed; reload before saving",
                    "current_config_version": model.config_version,
                },
            )
        changed = body.model_dump(exclude_unset=True, exclude={"expected_config_version"})
        for key, value in changed.items():
            setattr(model, key, value)
        model.config_version += 1
        model.updated_by = actor_id
        session.add(model)
        publish_and_persist(
            session,
            build_domain_event(
                "model.configuration.updated",
                actor_id=actor_id,
                asset_kind="model",
                asset_id=model.id,
                project_id=model.project_id,
                tenant_id=model.tenant_id,
                payload={
                    "config_version": model.config_version,
                    "changed_fields": sorted(changed),
                },
            ),
        )
        session.commit()
        session.refresh(model)
        return ModelAssetRead.model_validate(model)


__all__ = ["router"]
