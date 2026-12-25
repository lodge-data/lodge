"""Authorized model assets, runs, and compute-governance routes."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response, status
from sqlalchemy.exc import IntegrityError
from sqlmodel import col, select

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    parse_actor,
    verify_project_capability,
    verify_project_export_controls,
    verify_project_irb_active,
)
from backend.api.modeling.errors import ModelingRoute
from backend.api.modeling.run_input_access import (
    authorized_run_videos,
    require_release_for_unapproved_code,
)
from backend.core.auth.base import AuthUser
from backend.core.ontology.branch_scope import current_project_branch_id, visible_scoped_row_or_none
from backend.core.ontology.branch_visibility import owned_by_clause
from backend.models.modeling.lifecycle import (
    ModelAsset,
    ModelRelease,
    ModelRun,
    ModelVersion,
)
from backend.models.projects.projects import Project
from backend.modules.modeling import (
    ModelAdmissionError,
    admit_model_run,
    create_model_asset,
    release_model_version,
    request_model_run_cancel,
)
from backend.modules.modeling.contracts import (
    ModelAssetCreate,
    ModelAssetRead,
    ModelReleaseCreate,
    ModelReleaseRead,
    ModelRunCreate,
    ModelRunRead,
    ModelVersionRead,
)
from backend.modules.modeling.history_admission import available_history
from backend.modules.modeling.item_editors import require_model_change_allowed
from backend.modules.modeling.snapshot_access import require_run, require_version
from backend.modules.project_branches.service import active_branch
from backend.workers.modeling import dispatch_model_run

router = APIRouter(tags=["models"], route_class=ModelingRoute)


def _raise_admission(exc: ModelAdmissionError) -> None:
    raise HTTPException(
        status_code=exc.status_code,
        detail={"code": exc.code, "message": exc.message},
    ) from exc


def _selected_branch(
    session,
    *,
    project: Project,
    branch_id: uuid.UUID | None,
) -> uuid.UUID | None:
    if (
        branch_id is not None
        and active_branch(session, project=project, branch_id=branch_id) is None
    ):
        raise HTTPException(status_code=404, detail="Active project branch not found")
    return branch_id


def _model_or_404(session, model_id: uuid.UUID, user: AuthUser, capability: str) -> ModelAsset:
    model = visible_scoped_row_or_none(session, ModelAsset, model_id)
    if model is None or model.archived_at is not None:
        raise HTTPException(status_code=404, detail="Model not found")
    verify_project_capability(
        session,
        model.project_id,
        user,
        capability,
        detail="Model not found",
    )
    require_model_change_allowed(session, model, capability)
    return model


@router.post(
    "/projects/{project_id}/models",
    response_model=ModelAssetRead,
    status_code=status.HTTP_201_CREATED,
)
def create_model(
    project_id: uuid.UUID,
    body: ModelAssetCreate,
    branch_id: uuid.UUID | None = Header(default=None, alias="X-Lodge-Branch-Id"),
    user: AuthUser = Depends(get_current_user),
) -> ModelAssetRead:
    actor_id = parse_actor(user)
    with get_session() as session:
        verify_project_capability(session, project_id, user, "model.write")
        project = session.get(Project, project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="Project not found")
        selected_branch = _selected_branch(
            session,
            project=project,
            branch_id=branch_id,
        )
        verify_project_irb_active(
            session,
            project_id,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        verify_project_export_controls(
            session,
            project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        try:
            model = create_model_asset(
                session,
                tenant_id=project.tenant_id,
                project_id=project_id,
                project_branch_id=selected_branch,
                actor_id=actor_id,
                body=body,
            )
            session.commit()
        except ModelAdmissionError as exc:
            session.rollback()
            _raise_admission(exc)
        except IntegrityError:
            session.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="An active model with this name already exists",
            ) from None
        session.refresh(model)
        return ModelAssetRead.model_validate(model)


@router.get("/projects/{project_id}/models", response_model=list[ModelAssetRead])
def list_models(
    project_id: uuid.UUID,
    branch_id: uuid.UUID | None = Header(default=None, alias="X-Lodge-Branch-Id"),
    include_archived: bool = Query(default=False),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    user: AuthUser = Depends(get_current_user),
) -> list[ModelAssetRead]:
    with get_session() as session:
        verify_project_capability(session, project_id, user, "model.read")
        project = session.get(Project, project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="Project not found")
        _selected_branch(session, project=project, branch_id=branch_id)
        query = select(ModelAsset).where(
            ModelAsset.project_id == project_id,
            ModelAsset.project_branch_id == branch_id,
        )
        if not include_archived:
            query = query.where(col(ModelAsset.archived_at).is_(None))
        rows = session.exec(
            query.order_by(col(ModelAsset.updated_at).desc()).limit(limit).offset(offset)
        ).all()
        return [ModelAssetRead.model_validate(row) for row in rows]


@router.get("/models/{model_id}", response_model=ModelAssetRead)
def get_model(
    model_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> ModelAssetRead:
    with get_session() as session:
        return ModelAssetRead.model_validate(_model_or_404(session, model_id, user, "model.read"))


@router.post(
    "/models/{model_id}/runs",
    response_model=ModelRunRead,
    status_code=status.HTTP_202_ACCEPTED,
)
def create_run(
    model_id: uuid.UUID,
    body: ModelRunCreate,
    user: AuthUser = Depends(get_current_user),
) -> ModelRunRead:
    actor_id = parse_actor(user)
    with get_session() as session:
        model = _model_or_404(session, model_id, user, "model.train")
        verify_project_irb_active(
            session,
            model.project_id,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        verify_project_export_controls(
            session,
            model.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
        )
        videos = authorized_run_videos(session, model=model, body=body, user=user)
        require_release_for_unapproved_code(session, model=model, body=body, user=user)
        try:
            run = admit_model_run(session, model=model, actor_id=actor_id, body=body, videos=videos)
            session.commit()
        except ModelAdmissionError as exc:
            session.rollback()
            _raise_admission(exc)
        session.refresh(run)
        read = ModelRunRead.model_validate(run)
    dispatch_model_run(run.id, session_factory=get_session)
    return read


@router.get("/models/{model_id}/runs", response_model=list[ModelRunRead])
def list_model_runs(
    model_id: uuid.UUID,
    response: Response,
    available_only: bool = Query(default=False),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    user: AuthUser = Depends(get_current_user),
) -> list[ModelRunRead]:
    with get_session() as session:
        model = _model_or_404(session, model_id, user, "model.read")
        rows = session.exec(
            select(ModelRun)
            .where(
                ModelRun.model_id == model.id,
                owned_by_clause(ModelRun, current_project_branch_id()),
            )
            .order_by(col(ModelRun.created_at).desc(), col(ModelRun.id).desc())
            .limit(limit)
            .offset(offset)
        ).all()
        admitted = available_history(
            session, rows, require_run, response, available_only=available_only
        )
        return [ModelRunRead.model_validate(row) for row in admitted]


@router.get("/model-runs/{run_id}", response_model=ModelRunRead)
def get_model_run(
    run_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> ModelRunRead:
    with get_session() as session:
        run = visible_scoped_row_or_none(session, ModelRun, run_id)
        if run is None:
            raise HTTPException(status_code=404, detail="Model run not found")
        _model_or_404(session, run.model_id, user, "model.read")
        require_run(session, run)
        return ModelRunRead.model_validate(run)


@router.post(
    "/model-runs/{run_id}/cancel",
    response_model=ModelRunRead,
    status_code=status.HTTP_202_ACCEPTED,
)
def cancel_model_run(
    run_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> ModelRunRead:
    actor_id = parse_actor(user)
    with get_session() as session:
        run = visible_scoped_row_or_none(session, ModelRun, run_id)
        if run is None:
            raise HTTPException(status_code=404, detail="Model run not found")
        _model_or_404(session, run.model_id, user, "model.train")
        require_run(session, run)
        request_model_run_cancel(session, run=run, actor_id=actor_id)
        session.commit()
        session.refresh(run)
        read = ModelRunRead.model_validate(run)
    dispatch_model_run(run.id, session_factory=get_session)
    return read


@router.get("/models/{model_id}/versions", response_model=list[ModelVersionRead])
def list_model_versions(
    model_id: uuid.UUID,
    response: Response,
    available_only: bool = Query(default=False),
    limit: int | None = Query(default=None, ge=1, le=500),
    user: AuthUser = Depends(get_current_user),
) -> list[ModelVersionRead]:
    with get_session() as session:
        model = _model_or_404(session, model_id, user, "model.read")
        query = (
            select(ModelVersion)
            .where(
                ModelVersion.model_id == model.id,
                ModelVersion.project_branch_id == model.project_branch_id,
            )
            .order_by(col(ModelVersion.version).desc())
        )
        rows = session.exec(query.limit(limit) if limit is not None else query).all()
        admitted = available_history(
            session, rows, require_version, response, available_only=available_only
        )
        return [ModelVersionRead.model_validate(row) for row in admitted]


@router.post(
    "/models/{model_id}/releases",
    response_model=ModelReleaseRead,
    status_code=status.HTTP_201_CREATED,
)
def create_release(
    model_id: uuid.UUID,
    body: ModelReleaseCreate,
    user: AuthUser = Depends(get_current_user),
) -> ModelReleaseRead:
    actor_id = parse_actor(user)
    with get_session() as session:
        model = _model_or_404(session, model_id, user, "model.release")
        try:
            release = release_model_version(
                session,
                model=model,
                version_id=body.model_version_id,
                channel=body.channel,
                actor_id=actor_id,
            )
            session.commit()
        except ModelAdmissionError as exc:
            session.rollback()
            _raise_admission(exc)
        session.refresh(release)
        return ModelReleaseRead.model_validate(release)


@router.get("/models/{model_id}/releases", response_model=list[ModelReleaseRead])
def list_model_releases(
    model_id: uuid.UUID,
    response: Response,
    available_only: bool = Query(default=False),
    active_only: bool = Query(default=False),
    user: AuthUser = Depends(get_current_user),
) -> list[ModelReleaseRead]:
    with get_session() as session:
        model = _model_or_404(session, model_id, user, "model.read")
        query = select(ModelRelease).where(ModelRelease.model_id == model.id)
        if active_only:
            query = query.where(col(ModelRelease.superseded_at).is_(None))
        rows = session.exec(query.order_by(col(ModelRelease.released_at).desc())).all()

        def require_release(session, row):
            version = visible_scoped_row_or_none(session, ModelVersion, row.model_version_id)
            if version is None:
                raise HTTPException(404, "Model version not found")
            require_version(session, version)

        admitted = available_history(
            session, rows, require_release, response, available_only=available_only
        )
        return [ModelReleaseRead.model_validate(row) for row in admitted]
