"""Shared live-serving rate-card and committed-cost calculations."""

from __future__ import annotations

import math
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import and_, func
from sqlalchemy.orm.attributes import set_committed_value
from sqlmodel import Session, col, select, update

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.modeling.serving import (
    ModelDeployment,
    ModelInferencePolicy,
    ModelInferenceRequest,
    ModelServingProfile,
)

_ACTIVE_DEPLOYMENT_STATUSES = ("queued", "provisioning", "ready", "stopping")
_IN_FLIGHT_REQUEST_STATUSES = ("admitted", "running")
#: Three times the 300 s Azure ingress timeout: no live request outlives this,
#: so rows orphaned by a process crash or deploy restart stop holding slots.
IN_FLIGHT_STALE_SECONDS = 900


@dataclass(frozen=True)
class PolicySpend:
    committed_microusd: int
    active_deployments: int


@dataclass(frozen=True)
class PolicyRequestCounts:
    active: int
    last_minute: int
    today: int


def policy_spend(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID | None,
    month_start: datetime,
) -> PolicySpend:
    """This month's committed cost and active deployments under one policy scope.

    Every branch's deployments spend the same policy budget. Only aggregates
    are read, so no other scope's deployment row enters this session.
    """
    query = select(
        func.coalesce(
            func.sum(
                func.coalesce(
                    ModelDeployment.actual_cost_microusd,
                    ModelDeployment.accrued_cost_microusd,
                )
            ),
            0,
        ),
        func.count().filter(col(ModelDeployment.status).in_(_ACTIVE_DEPLOYMENT_STATUSES)),
    ).where(
        ModelDeployment.tenant_id == tenant_id,
        ModelDeployment.created_at >= month_start,
    )
    if project_id is not None:
        query = query.where(ModelDeployment.project_id == project_id)
    committed, active = session.exec(
        query.execution_options(include_all_project_branches=True)
    ).one()
    return PolicySpend(committed_microusd=int(committed), active_deployments=int(active))


def policy_request_counts(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID | None,
    now: datetime,
) -> PolicyRequestCounts:
    """In-flight, last-minute and today's requests under one policy scope.

    Quotas limit the shared serving resource, so every branch's requests count:
    branches using one Main deployment must not each get their own quota. One
    statement, counts only.
    """
    minute_start = now - timedelta(minutes=1)
    day_start = datetime(now.year, now.month, now.day, tzinfo=timezone.utc)
    in_flight_cutoff = now - timedelta(seconds=IN_FLIGHT_STALE_SECONDS)
    query = select(
        func.count().filter(
            and_(
                col(ModelInferenceRequest.status).in_(_IN_FLIGHT_REQUEST_STATUSES),
                col(ModelInferenceRequest.updated_at) >= in_flight_cutoff,
            )
        ),
        func.count().filter(col(ModelInferenceRequest.created_at) >= minute_start),
        func.count().filter(col(ModelInferenceRequest.created_at) >= day_start),
    ).where(ModelInferenceRequest.tenant_id == tenant_id)
    if project_id is not None:
        query = query.where(ModelInferenceRequest.project_id == project_id)
    active, minute, day = session.exec(
        query.execution_options(include_all_project_branches=True)
    ).one()
    return PolicyRequestCounts(active=int(active), last_minute=int(minute), today=int(day))


def policy_usage_cost(
    session: Session,
    *,
    policy: ModelInferencePolicy,
    deployment: ModelDeployment,
    month_start: datetime,
) -> int:
    return policy_spend(
        session,
        tenant_id=deployment.tenant_id,
        project_id=deployment.project_id if policy.project_id is not None else None,
        month_start=month_start,
    ).committed_microusd


def accrue_deployment_cost(
    session: Session,
    deployment: ModelDeployment,
    cost: int,
) -> None:
    """Add one request's cost to the deployment's meter in the same transaction.

    A branch using a Main deployment records its request, and that request's
    cost, in the branch. The deployment's meter still counts everything it
    served, or a branch could spend Main's budget unseen. Every caller moves it
    by one atomic increment of this one column in the deployment owner's scope,
    so concurrent requests never lose an update and a branch never rewrites
    Main's row.
    """
    if cost == 0:
        return
    # Pending writes flush in the caller's scope, before the owner's.
    session.flush()
    with selected_branch_scope(deployment.project_branch_id):
        accrued = session.execute(
            update(ModelDeployment)
            .where(col(ModelDeployment.id) == deployment.id)
            .values(accrued_cost_microusd=ModelDeployment.accrued_cost_microusd + cost)
            .returning(col(ModelDeployment.accrued_cost_microusd))
            .execution_options(synchronize_session=False)
        ).scalar_one()
    set_committed_value(deployment, "accrued_cost_microusd", accrued)


def request_cost_ceiling(profile: ModelServingProfile) -> int:
    seconds = profile.request_timeout_seconds
    cpu = math.ceil(profile.cpu_rate_microusd_per_second * profile.cpu_millicores * seconds / 1000)
    memory = math.ceil(
        profile.memory_gib_rate_microusd_per_second * profile.memory_mib * seconds / 1024
    )
    gpu = profile.gpu_rate_microusd_per_second * profile.accelerator_count * seconds
    return cpu + memory + gpu


def accrued_request_cost(profile: ModelServingProfile, latency_ms: int) -> int:
    cpu = profile.cpu_rate_microusd_per_second * profile.cpu_millicores * latency_ms
    memory = profile.memory_gib_rate_microusd_per_second * profile.memory_mib * latency_ms
    gpu = profile.gpu_rate_microusd_per_second * profile.accelerator_count * latency_ms
    return math.ceil(cpu / 1_000_000) + math.ceil(memory / 1_024_000) + math.ceil(gpu / 1000)


__all__ = [
    "IN_FLIGHT_STALE_SECONDS",
    "PolicyRequestCounts",
    "PolicySpend",
    "accrue_deployment_cost",
    "accrued_request_cost",
    "policy_request_counts",
    "policy_spend",
    "policy_usage_cost",
    "request_cost_ceiling",
]
