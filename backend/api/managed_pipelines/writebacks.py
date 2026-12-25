"""Managed-pipeline writeback review and retry APIs."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlmodel import select

from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import get_session, parse_actor, verify_project_capability
from backend.api.managed_pipelines.helpers import _load_definition_project, _load_run_project
from backend.core.auth.base import AuthUser
from backend.models.pipelines import ManagedPipelineRunNode, ManagedPipelineWritebackEffect
from backend.modules.managed_pipelines.runtime.writeback import (
    approve_effect,
    cancel_effect,
    retry_effect,
)
from backend.modules.managed_pipelines.service import ManagedPipelineValidationError

router = APIRouter()


class ManagedPipelineWritebackEffectRead(BaseModel):
    id: uuid.UUID
    run_id: uuid.UUID
    run_node_id: uuid.UUID
    definition_id: uuid.UUID
    project_id: uuid.UUID
    effect_key: str
    status: str
    target_kind: str
    target_id: Optional[uuid.UUID]
    artifact_kind: Optional[str]
    artifact_id: Optional[uuid.UUID]
    payload: dict[str, Any]
    result: dict[str, Any]
    attempt_count: int
    last_status_code: Optional[int]
    last_error: Optional[str]
    approved_by: Optional[uuid.UUID]
    approved_at: Optional[datetime]
    cancelled_by: Optional[uuid.UUID]
    cancelled_at: Optional[datetime]
    sent_at: Optional[datetime]
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


@router.get("/runs/{run_id}/writebacks", response_model=list[ManagedPipelineWritebackEffectRead])
def list_run_writebacks(
    run_id: uuid.UUID,
    user: AuthUser = Depends(require_tenant_capability("tenant.pipeline.manage")),
) -> list[ManagedPipelineWritebackEffectRead]:
    with get_session() as session:
        _project, run = _load_run_project(session, run_id, user)
        verify_project_capability(
            session,
            run.project_id,
            user,
            "pipeline.read",
            is_admin=user.is_admin,
        )
        effects = session.scalars(
            select(ManagedPipelineWritebackEffect).where(
                ManagedPipelineWritebackEffect.run_id == run_id
            )
        ).all()
        for effect in effects:
            _require_effect_content(session, effect)
        return [ManagedPipelineWritebackEffectRead.model_validate(effect) for effect in effects]


@router.post(
    "/writebacks/{effect_id}/approve",
    response_model=ManagedPipelineWritebackEffectRead,
)
def approve_writeback(
    effect_id: uuid.UUID,
    user: AuthUser = Depends(require_tenant_capability("tenant.pipeline.manage")),
) -> ManagedPipelineWritebackEffectRead:
    return _mutate_effect(effect_id, user, "approve")


@router.post(
    "/writebacks/{effect_id}/cancel",
    response_model=ManagedPipelineWritebackEffectRead,
)
def cancel_writeback(
    effect_id: uuid.UUID,
    user: AuthUser = Depends(require_tenant_capability("tenant.pipeline.manage")),
) -> ManagedPipelineWritebackEffectRead:
    return _mutate_effect(effect_id, user, "cancel")


@router.post(
    "/writebacks/{effect_id}/retry",
    response_model=ManagedPipelineWritebackEffectRead,
)
def retry_writeback(
    effect_id: uuid.UUID,
    user: AuthUser = Depends(require_tenant_capability("tenant.pipeline.manage")),
) -> ManagedPipelineWritebackEffectRead:
    return _mutate_effect(effect_id, user, "retry")


def _mutate_effect(
    effect_id: uuid.UUID,
    user: AuthUser,
    action: str,
) -> ManagedPipelineWritebackEffectRead:
    actor_id = parse_actor(user)
    with get_session() as session:
        effect = session.get(ManagedPipelineWritebackEffect, effect_id)
        if effect is None:
            raise HTTPException(status_code=404, detail="writeback effect not found")
        _load_definition_project(session, effect.definition_id, user)
        verify_project_capability(
            session,
            effect.project_id,
            user,
            "pipeline.writeback.approve",
            is_admin=user.is_admin,
        )
        _require_effect_content(session, effect)
        try:
            if action == "approve":
                updated = approve_effect(session, effect=effect, actor_id=actor_id)
            elif action == "cancel":
                updated = cancel_effect(session, effect=effect, actor_id=actor_id)
            elif action == "retry":
                updated = retry_effect(session, effect=effect)
            else:  # pragma: no cover
                raise AssertionError(action)
        except ManagedPipelineValidationError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        session.commit()
        session.refresh(updated)
        _require_effect_content(session, updated)
        return ManagedPipelineWritebackEffectRead.model_validate(updated)


def _require_effect_content(session, effect) -> None:
    from backend.modules.managed_pipelines.runtime.snapshot_access import require_output_snapshot

    node = session.get(ManagedPipelineRunNode, effect.run_node_id)
    if node is None or node.project_id != effect.project_id or node.run_id != effect.run_id:
        raise HTTPException(status_code=404, detail="writeback source is unavailable")
    try:
        require_output_snapshot(session, node, effect.payload, operation="read")
    except ManagedPipelineValidationError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
