"""Authorized live-model deployment and inference routes."""

from __future__ import annotations

import json
import uuid
from typing import NoReturn

from fastapi import APIRouter, Depends, Header, HTTPException, Query, status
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
from backend.core.auth.base import AuthUser
from backend.core.ontology.branch_scope import (
    current_project_branch_id,
    visible_scoped_row_or_none,
)
from backend.core.ontology.branch_visibility import owned_by_clause
from backend.models.base import utcnow
from backend.models.modeling.lifecycle import ModelAsset
from backend.models.modeling.serving import ModelDeployment, ModelInferenceRequest
from backend.modules.events import build_domain_event, publish_and_persist
from backend.modules.modeling.deployment_reads import deployment_read
from backend.modules.modeling.deployments import (
    ModelDeploymentError,
    create_model_deployment,
    request_model_deployment_stop,
)
from backend.modules.modeling.inference import (
    ModelInferenceError,
    admit_inference,
    execute_inference,
)
from backend.modules.modeling.item_editors import require_model_change_allowed
from backend.modules.modeling.serving_contracts import (
    ModelDeploymentCreate,
    ModelDeploymentRead,
    ModelInferenceCreate,
    ModelInferenceRead,
    ModelInferenceStatus,
)
from backend.modules.modeling.serving_intents import require_serving_intent
from backend.workers.model_deployments import dispatch_model_deployment

router = APIRouter(tags=["models"], route_class=ModelingRoute)


def _raise_modeling_error(exc: ModelDeploymentError | ModelInferenceError) -> NoReturn:
    raise HTTPException(
        status_code=exc.status_code,
        detail={"code": exc.code, "message": exc.message},
    ) from exc


def _model_or_404(
    session,
    *,
    model_id: uuid.UUID,
    user: AuthUser,
    capability: str,
) -> ModelAsset:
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


def _deployment_or_404(
    session,
    *,
    deployment_id: uuid.UUID,
    user: AuthUser,
    capability: str,
) -> ModelDeployment:
    deployment = visible_scoped_row_or_none(session, ModelDeployment, deployment_id)
    if deployment is None:
        raise HTTPException(status_code=404, detail="Model deployment not found")
    _model_or_404(
        session,
        model_id=deployment.model_id,
        user=user,
        capability=capability,
    )
    return deployment


@router.post(
    "/models/{model_id}/deployments",
    response_model=ModelDeploymentRead,
    status_code=status.HTTP_202_ACCEPTED,
)
def create_deployment(
    model_id: uuid.UUID,
    body: ModelDeploymentCreate,
    user: AuthUser = Depends(get_current_user),
) -> ModelDeploymentRead:
    actor_id = parse_actor(user)
    with get_session() as session:
        model = _model_or_404(
            session,
            model_id=model_id,
            user=user,
            capability="model.release",
        )
        verify_project_irb_active(
            session,
            model.project_id,
            operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
        )
        verify_project_export_controls(
            session,
            model.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
        )
        try:
            deployment = create_model_deployment(
                session,
                model=model,
                actor_id=actor_id,
                body=body,
            )
            session.commit()
        except ModelDeploymentError as exc:
            session.rollback()
            _raise_modeling_error(exc)
        except IntegrityError:
            session.rollback()
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "active_deployment_exists",
                    "message": "This release channel already has an active deployment",
                },
            ) from None
        session.refresh(deployment)
        response = deployment_read(session, deployment)
    dispatch_model_deployment(deployment.id, session_factory=get_session)
    return response


@router.get(
    "/models/{model_id}/deployments",
    response_model=list[ModelDeploymentRead],
)
def list_deployments(
    model_id: uuid.UUID,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    user: AuthUser = Depends(get_current_user),
) -> list[ModelDeploymentRead]:
    with get_session() as session:
        model = _model_or_404(
            session,
            model_id=model_id,
            user=user,
            capability="model.read",
        )
        deployments = session.exec(
            select(ModelDeployment)
            .where(
                ModelDeployment.model_id == model.id,
                ModelDeployment.project_branch_id == model.project_branch_id,
            )
            .order_by(col(ModelDeployment.created_at).desc())
            .limit(limit)
            .offset(offset)
        ).all()
        return [deployment_read(session, row) for row in deployments]


@router.get(
    "/model-deployments/{deployment_id}",
    response_model=ModelDeploymentRead,
)
def get_deployment(
    deployment_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> ModelDeploymentRead:
    with get_session() as session:
        deployment = _deployment_or_404(
            session,
            deployment_id=deployment_id,
            user=user,
            capability="model.read",
        )
        return deployment_read(session, deployment)


@router.post(
    "/model-deployments/{deployment_id}/stop",
    response_model=ModelDeploymentRead,
    status_code=status.HTTP_202_ACCEPTED,
)
def stop_deployment(
    deployment_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> ModelDeploymentRead:
    actor_id = parse_actor(user)
    with get_session() as session:
        deployment = _deployment_or_404(
            session,
            deployment_id=deployment_id,
            user=user,
            capability="model.release",
        )
        try:
            request_model_deployment_stop(
                session,
                deployment=deployment,
                actor_id=actor_id,
            )
        except ModelDeploymentError as exc:
            session.rollback()
            _raise_modeling_error(exc)
        session.commit()
        session.refresh(deployment)
        response = deployment_read(session, deployment)
    dispatch_model_deployment(deployment.id, session_factory=get_session)
    return response


@router.post(
    "/model-deployments/{deployment_id}/infer",
    response_model=ModelInferenceRead,
)
def infer(
    deployment_id: uuid.UUID,
    body: ModelInferenceCreate,
    idempotency_key: str = Header(
        min_length=1,
        max_length=128,
        alias="Idempotency-Key",
    ),
    user: AuthUser = Depends(get_current_user),
) -> ModelInferenceRead:
    actor_id = parse_actor(user)
    with get_session() as session:
        deployment = _deployment_or_404(
            session,
            deployment_id=deployment_id,
            user=user,
            capability="model.infer",
        )
        verify_project_irb_active(
            session,
            deployment.project_id,
            operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
        )
        verify_project_export_controls(
            session,
            deployment.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
        )
        try:
            admission = admit_inference(
                session,
                deployment_id=deployment.id,
                actor_id=actor_id,
                idempotency_key=idempotency_key,
                rows=body.rows,
            )
            session.commit()
        except ModelInferenceError as exc:
            session.rollback()
            _raise_modeling_error(exc)
    if admission.replay is not None:
        return admission.replay
    try:
        return execute_inference(admission.request_id)
    except ModelInferenceError as exc:
        _raise_modeling_error(exc)


def _public_failure_message(message: str | None) -> str | None:
    if message is None:
        return None
    try:
        value = json.loads(message)
    except ValueError:
        return message
    if isinstance(value, dict):
        detail = value.get("error", value.get("detail"))
        if isinstance(detail, dict):
            detail = detail.get("message")
        if isinstance(detail, str):
            return detail
    return "Prediction failed."


def _inference_status(request: ModelInferenceRequest) -> ModelInferenceStatus:
    state = request.routing_state
    phase = {
        "waiting": "awaiting_runner",
        "claimed": "running_local",
        "reported": "running_local",
        "azure": "running_azure",
        "azure_started": "running_azure",
    }.get(str(state.get("phase")), request.status)
    if request.status in {"succeeded", "failed"}:
        phase = "cancelled" if state.get("cancel_requested_at") else request.status
    return ModelInferenceStatus(
        request_id=request.id,
        deployment_id=request.deployment_id,
        model_version_id=request.model_version_id,
        input_sha256=request.input_sha256,
        status=request.status,
        phase=phase,
        route=state.get("route"),
        fallback_reason=state.get("fallback_reason"),
        runner_name=state.get("runner_name"),
        row_count=request.row_count,
        created_at=request.created_at,
        started_at=request.started_at,
        completed_at=request.completed_at,
        cancel_requested=bool(state.get("cancel_requested_at")),
        error_code=request.terminal_error_code,
        error_message=_public_failure_message(request.terminal_error_message),
    )


@router.get(
    "/model-deployments/{deployment_id}/inference-requests/by-key/{idempotency_key}",
    response_model=ModelInferenceStatus,
)
def inference_request_by_key(
    deployment_id: uuid.UUID,
    idempotency_key: str,
    user: AuthUser = Depends(get_current_user),
) -> ModelInferenceStatus:
    with get_session() as session:
        deployment = _deployment_or_404(
            session, deployment_id=deployment_id, user=user, capability="model.read"
        )
        request = session.exec(
            select(ModelInferenceRequest).where(
                ModelInferenceRequest.deployment_id == deployment.id,
                ModelInferenceRequest.idempotency_key == idempotency_key,
                ModelInferenceRequest.requested_by == parse_actor(user),
                owned_by_clause(ModelInferenceRequest, current_project_branch_id()),
            )
        ).one_or_none()
        if request is None:
            raise HTTPException(404, "Inference request not found")
        require_serving_intent(session, request)
        return _inference_status(request)


@router.get("/model-inference-requests/{request_id}/result", response_model=ModelInferenceRead)
def inference_request_result(
    request_id: uuid.UUID, user: AuthUser = Depends(get_current_user)
) -> ModelInferenceRead:
    from backend.modules.modeling.inference_response import read_saved_response

    with get_session() as session:
        request = visible_scoped_row_or_none(session, ModelInferenceRequest, request_id)
        if request is None or request.requested_by != parse_actor(user):
            raise HTTPException(404, "Inference request not found")
        _deployment_or_404(
            session, deployment_id=request.deployment_id, user=user, capability="model.read"
        )
        try:
            return read_saved_response(session, request)
        except ModelInferenceError as exc:
            _raise_modeling_error(exc)


@router.post("/model-inference-requests/{request_id}/cancel", response_model=ModelInferenceStatus)
def cancel_inference_request(
    request_id: uuid.UUID, user: AuthUser = Depends(get_current_user)
) -> ModelInferenceStatus:
    with get_session() as session:
        request = visible_scoped_row_or_none(session, ModelInferenceRequest, request_id)
        if request is None or request.requested_by != parse_actor(user):
            raise HTTPException(404, "Inference request not found")
        _deployment_or_404(
            session, deployment_id=request.deployment_id, user=user, capability="model.infer"
        )
        require_serving_intent(session, request, capability="model.infer")
        request = session.exec(
            select(ModelInferenceRequest)
            .where(ModelInferenceRequest.id == request_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        ).one()
        if request.requested_by != parse_actor(user):
            raise HTTPException(404, "Inference request not found")
        _deployment_or_404(
            session, deployment_id=request.deployment_id, user=user, capability="model.infer"
        )
        require_serving_intent(session, request, capability="model.infer")
        if request.status in {"admitted", "running"}:
            request.status = "failed"
            request.completed_at = utcnow()
            request.terminal_error_code = "inference_cancelled"
            request.terminal_error_message = "Inference was cancelled by an operator"
            request.routing_state = {
                **request.routing_state,
                "phase": "cancelled",
                "cancel_requested_at": request.completed_at.isoformat(),
                "cancel_requested_by": str(parse_actor(user)),
            }
            publish_and_persist(
                session,
                build_domain_event(
                    "model.inference.failed",
                    actor_id=parse_actor(user),
                    asset_kind="model",
                    asset_id=request.model_id,
                    project_id=request.project_id,
                    tenant_id=request.tenant_id,
                    payload={
                        "request_id": str(request.id),
                        "deployment_id": str(request.deployment_id),
                        "input_sha256": request.input_sha256,
                        "error_code": "inference_cancelled",
                    },
                ),
            )
            session.add(request)
            session.commit()
        return _inference_status(request)
