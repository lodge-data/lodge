"""Tenant administration of self-hosted model runners.

Registering or rotating returns the runner token exactly once. Disabling a
runner refuses its token immediately; a run it holds then fails as
``runner_lost`` when its lease lapses.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlmodel import col, select

from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import get_session, parse_actor
from backend.api.modeling.compute_admin_routes import _admin_tenant_id
from backend.api.modeling.errors import ModelingRoute
from backend.core.auth.base import AuthUser
from backend.core.ops.audit_log import record_event
from backend.models.modeling.runners import ModelComputeRunner
from backend.modules.modeling.contracts import ModelComputeProfileRead
from backend.modules.modeling.runner_contracts import (
    ModelComputeRunnerCreate,
    ModelComputeRunnerIssued,
    ModelComputeRunnerRead,
)
from backend.modules.modeling.runner_registry import (
    RunnerRegistryError,
    disable_runner,
    register_runner,
    rotate_runner_token,
    tenant_runner_or_none,
)
from backend.modules.modeling.self_hosted_setup import (
    SelfHostedMachineCreate,
    SelfHostedMachineIssued,
    connect_self_hosted_machine,
)

router = APIRouter(
    prefix="/admin/model-compute/runners", tags=["model-compute"], route_class=ModelingRoute
)


def _raise(exc: RunnerRegistryError) -> None:
    raise HTTPException(
        status_code=exc.status_code, detail={"code": exc.code, "message": exc.message}
    ) from exc


def _commit_audited(
    session,
    user: AuthUser,
    event_type: str,
    runner: ModelComputeRunner,
    extra: dict[str, object] | None = None,
) -> None:
    """Commit the runner change together with its audit row, or neither."""

    session.add(runner)
    session.flush()
    record_event(
        session=session,
        event_type=event_type,
        actor=user,
        target_type="model_compute_runner",
        target_id=str(runner.id),
        details={
            "name": runner.name,
            "labels": list(runner.labels),
            "token_prefix": runner.token_prefix,
            **(extra or {}),
        },
        required=True,
    )


def _runner_or_404(
    session, tenant_id: uuid.UUID | None, runner_id: uuid.UUID
) -> ModelComputeRunner:
    runner = tenant_runner_or_none(session, tenant_id=tenant_id, runner_id=runner_id)
    if runner is None:
        raise HTTPException(status_code=404, detail="Runner not found")
    return runner


@router.post("", response_model=ModelComputeRunnerIssued, status_code=status.HTTP_201_CREATED)
def create_runner(
    body: ModelComputeRunnerCreate,
    user: AuthUser = Depends(require_tenant_capability("tenant.model_compute.manage")),
) -> ModelComputeRunnerIssued:
    actor_id = parse_actor(user)
    with get_session() as session:
        try:
            runner, token = register_runner(
                session,
                tenant_id=_admin_tenant_id(user),
                name=body.name,
                labels=body.labels,
                actor_id=actor_id,
            )
        except RunnerRegistryError as exc:
            _raise(exc)
        _commit_audited(session, user, "model.runner.registered", runner)
        session.refresh(runner)
        read = ModelComputeRunnerRead.model_validate(runner)
    return ModelComputeRunnerIssued(**read.model_dump(), token=token)


@router.get("", response_model=list[ModelComputeRunnerRead])
def list_runners(
    include_disabled: bool = Query(default=True),
    user: AuthUser = Depends(require_tenant_capability("tenant.model_compute.manage")),
) -> list[ModelComputeRunnerRead]:
    with get_session() as session:
        query = select(ModelComputeRunner).where(
            ModelComputeRunner.tenant_id == _admin_tenant_id(user)
        )
        if not include_disabled:
            query = query.where(ModelComputeRunner.enabled)
        rows = session.exec(
            query.order_by(col(ModelComputeRunner.enabled).desc(), col(ModelComputeRunner.name))
        ).all()
        return [ModelComputeRunnerRead.model_validate(row) for row in rows]


@router.post("/{runner_id}/disable", response_model=ModelComputeRunnerRead)
def disable_model_runner(
    runner_id: uuid.UUID,
    user: AuthUser = Depends(require_tenant_capability("tenant.model_compute.manage")),
) -> ModelComputeRunnerRead:
    with get_session() as session:
        runner = _runner_or_404(session, _admin_tenant_id(user), runner_id)
        if runner.enabled:
            disable_runner(runner)
            _commit_audited(session, user, "model.runner.disabled", runner)
        else:
            session.rollback()
        session.refresh(runner)
        return ModelComputeRunnerRead.model_validate(runner)


@router.post("/{runner_id}/rotate-token", response_model=ModelComputeRunnerIssued)
def rotate_model_runner_token(
    runner_id: uuid.UUID,
    user: AuthUser = Depends(require_tenant_capability("tenant.model_compute.manage")),
) -> ModelComputeRunnerIssued:
    with get_session() as session:
        runner = _runner_or_404(session, _admin_tenant_id(user), runner_id)
        try:
            token = rotate_runner_token(runner)
        except RunnerRegistryError as exc:
            session.rollback()
            _raise(exc)
        _commit_audited(session, user, "model.runner.token_rotated", runner)
        session.refresh(runner)
        read = ModelComputeRunnerRead.model_validate(runner)
    return ModelComputeRunnerIssued(**read.model_dump(), token=token)


@router.post(
    "/connect-machine",
    response_model=SelfHostedMachineIssued,
    status_code=status.HTTP_201_CREATED,
)
def connect_machine(
    body: SelfHostedMachineCreate,
    user: AuthUser = Depends(require_tenant_capability("tenant.model_compute.manage")),
) -> SelfHostedMachineIssued:
    actor_id = parse_actor(user)
    with get_session() as session:
        try:
            runner, token, profile, updated = connect_self_hosted_machine(
                session, tenant_id=_admin_tenant_id(user), actor_id=actor_id, body=body
            )
        except RunnerRegistryError as exc:
            session.rollback()
            _raise(exc)
        _commit_audited(
            session,
            user,
            "model.runner.registered",
            runner,
            {
                "profile_id": str(profile.id),
                "new_profile": body.new_group is not None,
                "policies_updated": updated,
            },
        )
        session.refresh(runner)
        session.refresh(profile)
        read = ModelComputeRunnerRead.model_validate(runner)
        return SelfHostedMachineIssued(
            runner=ModelComputeRunnerIssued(**read.model_dump(), token=token),
            profile=ModelComputeProfileRead.model_validate(profile),
            policies_updated=updated,
        )
