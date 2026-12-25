"""Connect a customer's GPU machine to Lodge in one transaction.

Connecting a machine registers a runner and makes the GPU group it serves (a
self-hosted compute profile) usable by every project: the profile and its
``self-hosted`` region are added to the tenant-wide compute policy and to every
enabled project policy, each of which keeps its own budget. The runner, the
profile, and the policy changes commit together, so a refusal never leaves a
runner nobody can send work to or a group no project may use.
"""

from __future__ import annotations

import re
import uuid

from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from backend.models.modeling.lifecycle import ModelComputePolicy, ModelComputeProfile
from backend.models.modeling.runners import RUNNER_LABEL_PATTERN, ModelComputeRunner
from backend.modules.modeling.contracts import (
    MAX_POLICY_PROFILES,
    MODEL_VERSION_ARTIFACT_CODE_ID,
    ModelComputeProfileRead,
    environment_for,
    runner_label_of,
)
from backend.modules.modeling.runner_contracts import ModelComputeRunnerIssued
from backend.modules.modeling.runner_registry import RunnerRegistryError, register_runner

SELF_HOSTED_REGION = "self-hosted"


class SelfHostedGroupCreate(BaseModel):
    """A new GPU group: the profile people pick when they run a model."""

    display_name: str = Field(min_length=1, max_length=256)
    label: str = Field(pattern=RUNNER_LABEL_PATTERN)
    hourly_rate_microusd: int = Field(gt=0)
    max_runtime_seconds: int = Field(ge=60, le=604_800)
    gpu_count_per_instance: int = Field(ge=0, le=8)

    @field_validator("display_name")
    @classmethod
    def _strip_display_name(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("display_name must not be blank")
        return stripped


class TenantComputeBudget(BaseModel):
    """The tenant-wide budget, required only when the tenant has no compute policy yet."""

    monthly_budget_microusd: int = Field(gt=0)
    per_run_limit_microusd: int = Field(gt=0)

    @model_validator(mode="after")
    def _per_run_within_month(self) -> "TenantComputeBudget":
        if self.per_run_limit_microusd > self.monthly_budget_microusd:
            raise ValueError("per_run_limit_microusd cannot exceed monthly_budget_microusd")
        return self


class SelfHostedMachineCreate(BaseModel):
    runner_name: str = Field(pattern=RUNNER_LABEL_PATTERN)
    #: Join an existing self-hosted GPU group ...
    profile_id: uuid.UUID | None = None
    #: ... or create a new one.
    new_group: SelfHostedGroupCreate | None = None
    budget: TenantComputeBudget | None = None

    @model_validator(mode="after")
    def _one_group(self) -> "SelfHostedMachineCreate":
        if (self.profile_id is None) == (self.new_group is None):
            raise ValueError("Give exactly one of profile_id or new_group")
        return self


class SelfHostedMachineIssued(BaseModel):
    """The connection response: the only time the runner token is shown."""

    runner: ModelComputeRunnerIssued
    profile: ModelComputeProfileRead
    #: Compute policies (tenant-wide and per project) that now allow the group.
    policies_updated: int


def _profile_name(label: str) -> str:
    """Profile names allow no '.', which labels do."""

    return re.sub(r"[^a-z0-9_-]", "-", label)


def _existing_group(
    session: Session, *, tenant_id: uuid.UUID | None, profile_id: uuid.UUID
) -> ModelComputeProfile:
    profile = session.get(ModelComputeProfile, profile_id)
    if (
        profile is None
        or profile.tenant_id != tenant_id
        or profile.provider != "self_hosted"
        or not profile.enabled
    ):
        raise RunnerRegistryError(
            "gpu_group_not_found", "That GPU group does not exist", status_code=404
        )
    return profile


def _new_group(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    actor_id: uuid.UUID,
    group: SelfHostedGroupCreate,
) -> ModelComputeProfile:
    environment = environment_for(group.label)
    taken = session.exec(
        select(ModelComputeProfile.id).where(
            ModelComputeProfile.tenant_id == tenant_id,
            ModelComputeProfile.provider == "self_hosted",
            ModelComputeProfile.environment_id == environment,
            ModelComputeProfile.enabled,
        )
    ).first()
    if taken is not None:
        raise RunnerRegistryError(
            "gpu_group_label_taken",
            f"A GPU group already uses the label {group.label}. Add the machine to that group.",
            status_code=409,
        )
    profile = ModelComputeProfile(
        tenant_id=tenant_id,
        created_by=actor_id,
        name=_profile_name(group.label),
        display_name=group.display_name,
        provider="self_hosted",
        region=SELF_HOSTED_REGION,
        instance_type="self-hosted",
        quota_name="self-hosted",
        cores_per_instance=1,
        tier="standard",
        gpu_count_per_instance=group.gpu_count_per_instance,
        max_instances=1,
        max_runtime_seconds=group.max_runtime_seconds,
        hourly_rate_microusd=group.hourly_rate_microusd,
        environment_id=environment,
        code_id=MODEL_VERSION_ARTIFACT_CODE_ID,
        runner_kind="approved_custom",
    )
    session.add(profile)
    try:
        session.flush()
    except IntegrityError as exc:
        raise RunnerRegistryError(
            "gpu_group_name_taken",
            f"A compute profile named {profile.name} already exists. Choose another label.",
            status_code=409,
        ) from exc
    return profile


def _allow(policy: ModelComputePolicy, profile: ModelComputeProfile, actor_id: uuid.UUID) -> None:
    """Add the group to one policy; lists are reassigned so the JSONB change is persisted."""

    profile_id = str(profile.id)
    if profile_id not in policy.allowed_profile_ids:
        if len(policy.allowed_profile_ids) >= MAX_POLICY_PROFILES:
            raise RunnerRegistryError(
                "compute_policy_full",
                f"A compute policy already allows {MAX_POLICY_PROFILES} profiles",
            )
        policy.allowed_profile_ids = [*policy.allowed_profile_ids, profile_id]
    region = profile.region.lower()
    if region not in policy.allowed_regions:
        policy.allowed_regions = [*policy.allowed_regions, region]
    if profile.gpu_count_per_instance > 0 and policy.max_concurrent_gpu_runs < 1:
        policy.max_concurrent_gpu_runs = 1
    policy.enabled = True
    policy.updated_by = actor_id


def _allow_everywhere(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    actor_id: uuid.UUID,
    profile: ModelComputeProfile,
    budget: TenantComputeBudget | None,
) -> int:
    policies = list(
        session.exec(
            select(ModelComputePolicy)
            .where(ModelComputePolicy.tenant_id == tenant_id)
            .with_for_update()
        ).all()
    )
    tenant_policy = next((row for row in policies if row.project_id is None), None)
    if tenant_policy is None:
        if budget is None:
            raise RunnerRegistryError(
                "compute_budget_required",
                "Set a monthly budget: this organization has no model compute budget yet",
            )
        tenant_policy = ModelComputePolicy(
            tenant_id=tenant_id,
            project_id=None,
            monthly_budget_microusd=budget.monthly_budget_microusd,
            per_run_limit_microusd=budget.per_run_limit_microusd,
            max_concurrent_runs=1,
            max_concurrent_gpu_runs=0,
            allowed_profile_ids=[],
            allowed_regions=[],
            updated_by=actor_id,
        )
        policies.append(tenant_policy)
    targets = [row for row in policies if row is tenant_policy or (row.project_id and row.enabled)]
    for policy in targets:
        _allow(policy, profile, actor_id)
        session.add(policy)
    return len(targets)


def connect_self_hosted_machine(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    actor_id: uuid.UUID,
    body: SelfHostedMachineCreate,
) -> tuple[ModelComputeRunner, str, ModelComputeProfile, int]:
    """Register the runner, create or join its group, and allow it (flushed, not committed)."""

    if body.new_group is not None:
        profile = _new_group(session, tenant_id=tenant_id, actor_id=actor_id, group=body.new_group)
    elif body.profile_id is not None:
        profile = _existing_group(session, tenant_id=tenant_id, profile_id=body.profile_id)
    else:
        raise RunnerRegistryError("gpu_group_required", "Choose a GPU group for the machine")
    updated = _allow_everywhere(
        session, tenant_id=tenant_id, actor_id=actor_id, profile=profile, budget=body.budget
    )
    runner, token = register_runner(
        session,
        tenant_id=tenant_id,
        name=body.runner_name,
        labels=[runner_label_of(profile.environment_id)],
        actor_id=actor_id,
    )
    return runner, token, profile, updated


__all__ = [
    "SELF_HOSTED_REGION",
    "SelfHostedGroupCreate",
    "SelfHostedMachineCreate",
    "SelfHostedMachineIssued",
    "TenantComputeBudget",
    "connect_self_hosted_machine",
]
