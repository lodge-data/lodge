"""Policy-checked model source sessions in Lodge's shared browser editor."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, status

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    parse_actor,
    verify_project_export_controls,
    verify_project_irb_active,
)
from backend.api.modeling.errors import ModelingRoute
from backend.api.modeling.routes import _model_or_404, _raise_admission
from backend.core.auth.base import AuthUser
from backend.models.workspaces.app_ide import AppIdeSessionRead, AppIdeSessionStatusRead
from backend.modules.app_workspaces.ide_filesystem import AppIdeFilesystemError
from backend.modules.app_workspaces.ide_runtime import (
    AppIdeSessionExpired,
    AppIdeSessionNotFound,
    AppIdeSessionStartError,
)
from backend.modules.app_workspaces.ide_sessions import (
    ide_session_is_ready,
    renew_ide_session_authorization,
)
from backend.modules.modeling.errors import ModelAdmissionError
from backend.modules.modeling.ide_sessions import (
    create_model_ide_session,
    model_ide_session,
    save_model_ide_session,
    stop_model_ide_session,
)
from backend.modules.modeling.source_contracts import ModelSourceBuild, ModelSourceRead
from backend.modules.modeling.source_service import source_read

router = APIRouter(
    prefix="/models/{model_id}/ide-sessions", tags=["models"], route_class=ModelingRoute
)


def _model(session, model_id: uuid.UUID, user: AuthUser):
    model = _model_or_404(session, model_id, user, "model.train")
    verify_project_irb_active(
        session, model.project_id, operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT
    )
    verify_project_export_controls(
        session, model.project_id, user, operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT
    )
    return model


def _failure(exc: Exception) -> None:
    if isinstance(exc, ModelAdmissionError):
        _raise_admission(exc)
    if isinstance(exc, AppIdeSessionExpired):
        code, http_status = "app_ide_session_expired", 410
    elif isinstance(exc, AppIdeSessionNotFound):
        code, http_status = "app_ide_session_missing", 404
    elif isinstance(exc, AppIdeSessionStartError):
        code, http_status = "app_ide_start_failed", 503
    else:
        code, http_status = "app_ide_save_failed", 503
    raise HTTPException(
        status_code=http_status, detail={"code": code, "message": str(exc)}
    ) from exc


@router.post("", response_model=AppIdeSessionRead)
def start_model_editor(
    model_id: uuid.UUID, body: ModelSourceBuild, user: AuthUser = Depends(get_current_user)
) -> AppIdeSessionRead:
    with get_session() as session:
        model = _model(session, model_id, user)
        try:
            row, url = create_model_ide_session(
                session, model, actor_id=parse_actor(user), expected_revision=body.expected_revision
            )
        except (ModelAdmissionError, AppIdeSessionStartError) as exc:
            session.rollback()
            _failure(exc)
            raise
        session.commit()
        return AppIdeSessionRead(
            id=row.id,
            launch_url=url,
            expires_at=row.expires_at,
            workspace_revision=row.workspace_revision,
        )


@router.get("/{session_id}", response_model=AppIdeSessionStatusRead)
def read_model_editor(
    model_id: uuid.UUID, session_id: uuid.UUID, user: AuthUser = Depends(get_current_user)
) -> AppIdeSessionStatusRead:
    with get_session() as session:
        model = _model(session, model_id, user)
        try:
            row = model_ide_session(
                session, model, session_id=session_id, actor_id=parse_actor(user)
            )
        except (AppIdeSessionNotFound, AppIdeSessionExpired) as exc:
            _failure(exc)
            raise
        renew_ide_session_authorization(row)
        session.add(row)
        session.commit()
        return AppIdeSessionStatusRead(
            id=row.id,
            status=row.status,
            sync_status=row.sync_status,
            expires_at=row.expires_at,
            workspace_revision=row.workspace_revision,
            ready=ide_session_is_ready(row),
        )


@router.post("/{session_id}/save", response_model=ModelSourceRead)
def save_model_editor(
    model_id: uuid.UUID, session_id: uuid.UUID, user: AuthUser = Depends(get_current_user)
) -> ModelSourceRead:
    with get_session() as session:
        model = _model(session, model_id, user)
        try:
            row = model_ide_session(
                session, model, session_id=session_id, actor_id=parse_actor(user), lock=True
            )
            tree = save_model_ide_session(session, model, row)
        except (
            ModelAdmissionError,
            AppIdeFilesystemError,
            AppIdeSessionNotFound,
            AppIdeSessionExpired,
        ) as exc:
            session.rollback()
            _failure(exc)
            raise
        session.commit()
        return source_read(tree)


@router.delete("/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
def close_model_editor(
    model_id: uuid.UUID, session_id: uuid.UUID, user: AuthUser = Depends(get_current_user)
) -> None:
    with get_session() as session:
        model = _model(session, model_id, user)
        try:
            row = model_ide_session(
                session, model, session_id=session_id, actor_id=parse_actor(user), lock=True
            )
            stop_model_ide_session(session, row)
        except (AppIdeSessionNotFound, AppIdeSessionExpired):
            return
        session.commit()
