"""Customer-visible effective live-serving capacity and headroom."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Literal

from sqlmodel import Session, col, select

from backend.models.base import utcnow
from backend.models.modeling.serving import (
    ModelInferencePolicy,
    ModelServingProfile,
)
from backend.modules.modeling.serving_contracts import (
    ModelServingCapacityRead,
    ModelServingProfileCapacityRead,
    ModelServingProfileRead,
)
from backend.modules.modeling.serving_cost import (
    policy_request_counts,
    policy_spend,
    request_cost_ceiling,
)


class ServingCapacityUnavailable(RuntimeError):
    pass


def _effective_policy(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
) -> tuple[ModelInferencePolicy, Literal["project", "tenant"]]:
    common = [ModelInferencePolicy.tenant_id == tenant_id, ModelInferencePolicy.enabled]
    policy = session.exec(
        select(ModelInferencePolicy).where(
            *common,
            ModelInferencePolicy.project_id == project_id,
        )
    ).one_or_none()
    if policy is not None:
        return policy, "project"
    policy = session.exec(
        select(ModelInferencePolicy).where(
            *common,
            col(ModelInferencePolicy.project_id).is_(None),
        )
    ).one_or_none()
    if policy is None:
        raise ServingCapacityUnavailable("No enabled model inference policy covers this project")
    return policy, "tenant"


def read_serving_capacity(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    now: datetime | None = None,
) -> ModelServingCapacityRead:
    observed_at = now or utcnow()
    policy, scope = _effective_policy(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
    )
    try:
        profile_ids = [uuid.UUID(value) for value in policy.allowed_profile_ids]
    except ValueError as exc:
        raise ServingCapacityUnavailable(
            "Inference policy contains an invalid serving profile identifier"
        ) from exc
    profiles = session.exec(
        select(ModelServingProfile)
        .where(
            ModelServingProfile.tenant_id == tenant_id,
            ModelServingProfile.enabled,
            col(ModelServingProfile.id).in_(profile_ids),
        )
        .order_by(col(ModelServingProfile.name))
    ).all()
    profiles = [profile for profile in profiles if profile.region.lower() in policy.allowed_regions]
    if not profiles:
        raise ServingCapacityUnavailable("Inference policy has no enabled serving profiles")
    month_start = datetime(observed_at.year, observed_at.month, 1, tzinfo=timezone.utc)
    # The policy budget and limits span every branch, as admission counts them.
    spend = policy_spend(
        session, tenant_id=tenant_id, project_id=policy.project_id, month_start=month_start
    )
    counts = policy_request_counts(
        session, tenant_id=tenant_id, project_id=policy.project_id, now=observed_at
    )
    committed = spend.committed_microusd
    return ModelServingCapacityRead(
        policy_id=policy.id,
        policy_scope=scope,
        month_start=month_start,
        monthly_budget_microusd=policy.monthly_budget_microusd,
        monthly_committed_microusd=committed,
        monthly_remaining_microusd=max(0, policy.monthly_budget_microusd - committed),
        active_deployments=spend.active_deployments,
        max_active_deployments=policy.max_active_deployments,
        concurrent_requests=counts.active,
        max_concurrent_requests=policy.max_concurrent_requests,
        requests_last_minute=counts.last_minute,
        max_requests_per_minute=policy.max_requests_per_minute,
        requests_today=counts.today,
        max_requests_per_day=policy.max_requests_per_day,
        profiles=[
            ModelServingProfileCapacityRead(
                **ModelServingProfileRead.model_validate(profile).model_dump(),
                request_cost_ceiling_microusd=request_cost_ceiling(profile),
            )
            for profile in profiles
        ],
    )


__all__ = ["ServingCapacityUnavailable", "read_serving_capacity"]
