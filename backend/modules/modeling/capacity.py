"""Read-only customer view of effective model compute policy and headroom."""

from __future__ import annotations

import uuid
from collections import Counter
from datetime import datetime, timezone

from sqlmodel import Session, col, select

from backend.models.base import utcnow
from backend.models.modeling.lifecycle import ModelComputePolicy, ModelComputeProfile, ModelRun
from backend.modules.modeling.compute_admission import ACTIVE_RUN_STATUSES
from backend.modules.modeling.contracts import (
    ModelComputeCapacityRead,
    ModelComputeOptionRead,
    runner_label_of,
)
from backend.modules.modeling.runner_registry import online_runner_counts


class ComputeCapacityUnavailable(ValueError):
    """The project has no enabled fail-closed compute policy."""


def _effective_policy(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
) -> ModelComputePolicy:
    common = [ModelComputePolicy.tenant_id == tenant_id, ModelComputePolicy.enabled]
    policy = session.exec(
        select(ModelComputePolicy).where(
            *common,
            ModelComputePolicy.project_id == project_id,
        )
    ).one_or_none()
    if policy is None:
        policy = session.exec(
            select(ModelComputePolicy).where(
                *common,
                col(ModelComputePolicy.project_id).is_(None),
            )
        ).one_or_none()
    if policy is None:
        raise ComputeCapacityUnavailable("No enabled model compute policy covers this project")
    return policy


def _scoped_runs(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID | None,
    month_start: datetime,
) -> list[ModelRun]:
    query = select(ModelRun).where(
        ModelRun.tenant_id == tenant_id,
        ModelRun.admitted_at >= month_start,
    )
    if project_id is not None:
        query = query.where(ModelRun.project_id == project_id)
    return list(session.exec(query).all())


def _runner_presence(
    profile: ModelComputeProfile, online: Counter[str] | None
) -> tuple[str | None, int | None]:
    if profile.provider != "self_hosted" or online is None:
        return None, None
    label = runner_label_of(profile.environment_id)
    return label, online[label]


def read_compute_capacity(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    now: datetime | None = None,
) -> ModelComputeCapacityRead:
    """Return current local headroom and policy-approved execution shapes.

    Azure capacity remains a submission-time preflight because quota is mutable;
    presenting a cached page read as a capacity reservation would be misleading.
    """

    policy = _effective_policy(session, tenant_id=tenant_id, project_id=project_id)
    current = now or utcnow()
    month_start = datetime(current.year, current.month, 1, tzinfo=timezone.utc)
    runs = _scoped_runs(
        session,
        tenant_id=tenant_id,
        project_id=policy.project_id,
        month_start=month_start,
    )
    committed = sum(
        run.actual_cost_microusd
        if run.actual_cost_microusd is not None
        else run.reserved_cost_microusd
        for run in runs
    )
    active = [run for run in runs if run.status in ACTIVE_RUN_STATUSES]
    allowed_ids = {uuid.UUID(value) for value in policy.allowed_profile_ids}
    profiles = list(
        session.exec(
            select(ModelComputeProfile)
            .where(
                ModelComputeProfile.tenant_id == tenant_id,
                ModelComputeProfile.enabled,
                col(ModelComputeProfile.id).in_(allowed_ids),
            )
            .order_by(col(ModelComputeProfile.hourly_rate_microusd), col(ModelComputeProfile.name))
        ).all()
    )
    profiles = [profile for profile in profiles if profile.region.lower() in policy.allowed_regions]
    gpu_profile_ids = {profile.id for profile in profiles if profile.gpu_count_per_instance > 0}
    online = (
        online_runner_counts(session, tenant_id=tenant_id, now=current)
        if any(profile.provider == "self_hosted" for profile in profiles)
        else None
    )
    return ModelComputeCapacityRead(
        policy_id=policy.id,
        policy_scope="project" if policy.project_id is not None else "tenant",
        month_start=month_start,
        monthly_budget_microusd=policy.monthly_budget_microusd,
        monthly_committed_microusd=committed,
        monthly_remaining_microusd=max(0, policy.monthly_budget_microusd - committed),
        per_run_limit_microusd=policy.per_run_limit_microusd,
        active_runs=len(active),
        max_concurrent_runs=policy.max_concurrent_runs,
        active_gpu_runs=sum(run.compute_profile_id in gpu_profile_ids for run in active),
        max_concurrent_gpu_runs=policy.max_concurrent_gpu_runs,
        profiles=[
            ModelComputeOptionRead(
                id=profile.id,
                display_name=profile.display_name,
                provider=profile.provider,
                region=profile.region,
                instance_type=profile.instance_type,
                tier=profile.tier,
                gpu_count_per_instance=profile.gpu_count_per_instance,
                runner_kind=profile.runner_kind,
                code_id=profile.code_id,
                environment_id=profile.environment_id,
                max_instances=profile.max_instances,
                max_runtime_seconds=profile.max_runtime_seconds,
                hourly_rate_microusd=profile.hourly_rate_microusd,
                quota_name=profile.quota_name,
                cores_per_instance=profile.cores_per_instance,
                runner_label=label,
                runners_online=count,
            )
            for profile in profiles
            for label, count in [_runner_presence(profile, online)]
        ],
    )
