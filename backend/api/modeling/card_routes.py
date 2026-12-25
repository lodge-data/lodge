"""Authorized model-card revision and evidence routes."""

from __future__ import annotations

import uuid
from typing import NoReturn

from fastapi import APIRouter, Depends, HTTPException, Query, status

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
from backend.core.auth.base import AuthUser
from backend.modules.modeling.card_contracts import ModelCardRead, ModelCardWrite
from backend.modules.modeling.cards import (
    ModelCardError,
    create_model_card_revision,
    latest_model_card,
    list_model_cards,
    read_model_card,
)

router = APIRouter(tags=["models"], route_class=ModelingRoute)


def _raise_card_error(exc: ModelCardError) -> NoReturn:
    raise HTTPException(
        status_code=exc.status_code,
        detail={"code": exc.code, "message": exc.message},
    ) from exc


@router.get("/models/{model_id}/model-card", response_model=ModelCardRead)
def get_latest_model_card(
    model_id: uuid.UUID,
    model_version_id: uuid.UUID | None = Query(default=None),
    user: AuthUser = Depends(get_current_user),
) -> ModelCardRead:
    with get_session() as session:
        model = _model_or_404(session, model_id, user, "model.read")
        try:
            return latest_model_card(
                session,
                model=model,
                model_version_id=model_version_id,
            )
        except ModelCardError as exc:
            _raise_card_error(exc)


@router.get("/models/{model_id}/model-cards", response_model=list[ModelCardRead])
def get_model_card_history(
    model_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> list[ModelCardRead]:
    with get_session() as session:
        model = _model_or_404(session, model_id, user, "model.read")
        return list_model_cards(session, model=model)


@router.post(
    "/models/{model_id}/model-cards",
    response_model=ModelCardRead,
    status_code=status.HTTP_201_CREATED,
)
def create_model_card(
    model_id: uuid.UUID,
    body: ModelCardWrite,
    user: AuthUser = Depends(get_current_user),
) -> ModelCardRead:
    actor_id = parse_actor(user)
    with get_session() as session:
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
        if body.review_status == "approved":
            _model_or_404(session, model_id, user, "model.release")
        try:
            revision = create_model_card_revision(
                session,
                model=model,
                actor_id=actor_id,
                body=body,
            )
            session.commit()
        except ModelCardError as exc:
            session.rollback()
            _raise_card_error(exc)
        session.refresh(revision)
        return read_model_card(session, revision)


__all__ = ["router"]
