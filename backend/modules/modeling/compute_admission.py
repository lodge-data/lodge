"""Transactional Lodge budget, concurrency, and compute-profile admission."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlmodel import Session, col, select

from backend.models.base import utcnow
from backend.models.modeling.lifecycle import (
    ModelAsset,
    ModelComputePolicy,
    ModelComputeProfile,
    ModelRun,
    ModelRunStatus,
    ModelVersion,
)
from backend.modules.modeling.contracts import ModelRunCreate
from backend.modules.modeling.runtime_compatibility import compute_runtime_compatibility
from backend.modules.modeling.runtime_resolution import (
    RuntimeCatalogError,
    resolve_compute_profile,
)

ACTIVE_RUN_STATUSES = {
    ModelRunStatus.QUEUED.value,
    ModelRunStatus.PROVISIONING.value,
    ModelRunStatus.RUNNING.value,
    ModelRunStatus.CANCELLING.value,
}


class ComputeAdmissionError(ValueError):
    """Internal compute rejection translated to the public admission error."""

    def __init__(self, code: str, message: str, *, status_code: int = 422) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


@dataclass(frozen=True)
class ComputeAdmission:
    profile: ModelComputeProfile
    policy: ModelComputePolicy
    reserved_cost_microusd: int
    admitted_at: datetime
    selection_source: str


def validate_model_runner_contract(
    model: ModelAsset,
    profile: ModelComputeProfile,
) -> None:
    """Bind development mode and code references to an approved compute profile."""

    result = compute_runtime_compatibility(model, profile)
    if not result.compatible:
        raise ComputeAdmissionError(
            result.code,
            result.detail,
            status_code=result.status_code,
        )


def _policy_for_update(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
) -> ModelComputePolicy:
    common = [ModelComputePolicy.tenant_id == tenant_id, ModelComputePolicy.enabled]
    policy = session.exec(
        select(ModelComputePolicy)
        .where(*common, ModelComputePolicy.project_id == project_id)
        .with_for_update()
    ).one_or_none()
    if policy is None:
        policy = session.exec(
            select(ModelComputePolicy)
            .where(*common, col(ModelComputePolicy.project_id).is_(None))
            .with_for_update()
        ).one_or_none()
    if policy is None:
        raise ComputeAdmissionError(
            "compute_policy_missing",
            "No enabled model compute policy covers this project",
            status_code=409,
        )
    return policy


def _cost_reserved_this_month(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID | None,
    now: datetime,
) -> int:
    month_start = datetime(now.year, now.month, 1, tzinfo=timezone.utc)
    query = select(ModelRun).where(
        ModelRun.tenant_id == tenant_id,
        ModelRun.admitted_at >= month_start,
    )
    if project_id is not None:
        query = query.where(ModelRun.project_id == project_id)
    return sum(
        run.actual_cost_microusd
        if run.actual_cost_microusd is not None
        else run.reserved_cost_microusd
        for run in session.exec(query).all()
    )


def _active_runs(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID | None,
) -> list[ModelRun]:
    query = select(ModelRun).where(
        ModelRun.tenant_id == tenant_id,
        col(ModelRun.status).in_(ACTIVE_RUN_STATUSES),
    )
    if project_id is not None:
        query = query.where(ModelRun.project_id == project_id)
    return list(session.exec(query).all())


def _validate_source_version(
    session: Session,
    *,
    model: ModelAsset,
    source_model_version_id: uuid.UUID | None,
    run_kind: str,
) -> None:
    if source_model_version_id is None:
        return
    version = session.get(ModelVersion, source_model_version_id)
    if (
        version is None
        or version.model_id != model.id
        or version.project_id != model.project_id
        or version.project_branch_id != model.project_branch_id
        or version.state == "retired"
    ):
        raise ComputeAdmissionError(
            "model_version_not_found", "Model version not found", status_code=404
        )
    if run_kind == "batch_predict" and version.state != "approved":
        raise ComputeAdmissionError(
            "model_version_not_approved",
            "Batch prediction requires an approved model version",
            status_code=409,
        )
    if run_kind == "train" and model.task_type != "video_events":
        raise ComputeAdmissionError(
            "source_version_not_allowed",
            "Training creates a new version and cannot start from a source version",
        )


def admit_compute(
    session: Session,
    *,
    model: ModelAsset,
    body: ModelRunCreate,
) -> ComputeAdmission:
    """Lock policy state and reserve bounded Lodge compute spend."""

    try:
        selection = resolve_compute_profile(
            session,
            model=model,
            override=body.compute_profile_id,
        )
    except RuntimeCatalogError as exc:
        raise ComputeAdmissionError(exc.code, exc.message, status_code=exc.status_code) from exc
    profile = session.get(ModelComputeProfile, selection.profile_id)
    if profile is None or not profile.enabled or profile.tenant_id != model.tenant_id:
        raise ComputeAdmissionError(
            "compute_profile_not_found", "Compute profile not found", status_code=404
        )
    validate_model_runner_contract(model, profile)
    policy = _policy_for_update(
        session,
        tenant_id=model.tenant_id,
        project_id=model.project_id,
    )
    allowed_profiles = {uuid.UUID(value) for value in policy.allowed_profile_ids}
    if profile.id not in allowed_profiles or profile.region.lower() not in policy.allowed_regions:
        raise ComputeAdmissionError(
            "compute_profile_forbidden",
            "Compute profile is not allowed by the active policy",
            status_code=403,
        )
    if body.requested_instances > profile.max_instances:
        raise ComputeAdmissionError(
            "instance_limit_exceeded", "Requested instances exceed profile limit"
        )
    if body.max_runtime_seconds > profile.max_runtime_seconds:
        raise ComputeAdmissionError(
            "runtime_limit_exceeded", "Requested runtime exceeds profile limit"
        )

    estimated_cost = (
        profile.hourly_rate_microusd * body.requested_instances * body.max_runtime_seconds + 3599
    ) // 3600
    if estimated_cost > policy.per_run_limit_microusd:
        raise ComputeAdmissionError(
            "per_run_budget_exceeded",
            "Estimated run cost exceeds the per-run budget",
            status_code=409,
        )
    active = _active_runs(
        session,
        tenant_id=model.tenant_id,
        project_id=policy.project_id,
    )
    if len(active) >= policy.max_concurrent_runs:
        raise ComputeAdmissionError(
            "concurrency_quota_exceeded",
            "Model run concurrency quota is exhausted",
            status_code=409,
        )
    if profile.gpu_count_per_instance > 0:
        gpu_profile_ids = {
            row.id
            for row in session.exec(
                select(ModelComputeProfile).where(ModelComputeProfile.gpu_count_per_instance > 0)
            ).all()
        }
        if sum(run.compute_profile_id in gpu_profile_ids for run in active) >= (
            policy.max_concurrent_gpu_runs
        ):
            raise ComputeAdmissionError(
                "gpu_concurrency_quota_exceeded",
                "GPU model run concurrency quota is exhausted",
                status_code=409,
            )
    now = utcnow()
    spent = _cost_reserved_this_month(
        session,
        tenant_id=model.tenant_id,
        project_id=policy.project_id,
        now=now,
    )
    if spent + estimated_cost > policy.monthly_budget_microusd:
        raise ComputeAdmissionError(
            "monthly_budget_exceeded",
            "Estimated run cost would exceed the monthly model budget",
            status_code=409,
        )
    _validate_source_version(
        session,
        model=model,
        source_model_version_id=body.source_model_version_id,
        run_kind=body.run_kind,
    )
    return ComputeAdmission(profile, policy, estimated_cost, now, selection.source)
