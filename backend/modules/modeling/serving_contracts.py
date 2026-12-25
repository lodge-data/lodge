"""Validated HTTP and service contracts for live model serving and inference."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator


class ModelServingProfileCreate(BaseModel):
    name: str = Field(min_length=1, max_length=128, pattern=r"^[a-z0-9][a-z0-9_-]*$")
    display_name: str = Field(min_length=1, max_length=256)
    region: str = Field(min_length=1, max_length=64)
    runtime_kind: Literal[
        "builtin_tabular", "lodge_m1_extractor", "lodge_m2_encoder", "lodge_m3_resolver"
    ] = "builtin_tabular"
    workload_profile_name: str = Field(default="Consumption", min_length=1, max_length=128)
    accelerator_name: str | None = Field(default=None, max_length=128)
    accelerator_count: int = Field(default=0, ge=0, le=8)
    accelerator_memory_mib: int = Field(default=0, ge=0, le=1_048_576)
    cpu_millicores: int = Field(ge=250, le=24_000)
    memory_mib: int = Field(ge=512, le=220_000)
    max_replicas: int = Field(default=3, ge=1, le=100)
    concurrent_requests: int = Field(default=10, ge=1, le=1000)
    request_timeout_seconds: int = Field(default=60, ge=1, le=300)
    max_request_rows: int = Field(default=1000, ge=1, le=100_000)
    max_request_bytes: int = Field(default=1_048_576, ge=1024, le=104_857_600)
    cpu_rate_microusd_per_second: int = Field(ge=0)
    memory_gib_rate_microusd_per_second: int = Field(ge=0)
    gpu_rate_microusd_per_second: int = Field(default=0, ge=0)
    rate_source: str = Field(default="configured", min_length=1, max_length=64)

    @model_validator(mode="after")
    def _require_accelerator_for_gpu_runtime(self) -> "ModelServingProfileCreate":
        if self.accelerator_count < 1:
            if self.runtime_kind == "lodge_m1_extractor":
                raise ValueError("the Lodge M1 runtime requires at least one GPU")
            if self.runtime_kind == "lodge_m3_resolver":
                raise ValueError("the Lodge M3 runtime requires at least one GPU")
        return self


class ModelServingProfileRead(ModelServingProfileCreate):
    id: uuid.UUID
    tenant_id: uuid.UUID | None
    provider: str
    enabled: bool
    rate_updated_at: datetime | None
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class ModelServingProfileCapacityRead(ModelServingProfileRead):
    request_cost_ceiling_microusd: int


class ModelServingCapacityRead(BaseModel):
    policy_id: uuid.UUID
    policy_scope: Literal["project", "tenant"]
    month_start: datetime
    monthly_budget_microusd: int
    monthly_committed_microusd: int
    monthly_remaining_microusd: int
    active_deployments: int
    max_active_deployments: int
    concurrent_requests: int
    max_concurrent_requests: int
    requests_last_minute: int
    max_requests_per_minute: int
    requests_today: int
    max_requests_per_day: int
    profiles: list[ModelServingProfileCapacityRead]


class ModelInferencePolicyUpsert(BaseModel):
    project_id: uuid.UUID | None = None
    monthly_budget_microusd: int = Field(ge=0)
    per_request_limit_microusd: int = Field(ge=0)
    max_active_deployments: int = Field(default=10, ge=1, le=1000)
    max_concurrent_requests: int = Field(default=20, ge=1, le=10_000)
    max_requests_per_minute: int = Field(default=120, ge=1, le=1_000_000)
    max_requests_per_day: int = Field(default=100_000, ge=1, le=100_000_000)
    allowed_profile_ids: list[uuid.UUID] = Field(min_length=1, max_length=128)
    allowed_regions: list[str] = Field(min_length=1, max_length=64)

    @model_validator(mode="after")
    def _normalize_inference_policy(self) -> "ModelInferencePolicyUpsert":
        if len(self.allowed_profile_ids) != len(set(self.allowed_profile_ids)):
            raise ValueError("allowed_profile_ids contains duplicates")
        regions = [region.strip().lower() for region in self.allowed_regions]
        if any(not region for region in regions) or len(regions) != len(set(regions)):
            raise ValueError("allowed_regions must contain unique non-blank values")
        self.allowed_regions = regions
        return self


class ModelInferencePolicyRead(ModelInferencePolicyUpsert):
    id: uuid.UUID
    tenant_id: uuid.UUID | None
    enabled: bool
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class ModelDeploymentCreate(BaseModel):
    channel: str = Field(min_length=1, max_length=64, pattern=r"^[a-z0-9][a-z0-9_-]*$")
    serving_profile_id: uuid.UUID | None = None


class ModelDeploymentRead(BaseModel):
    id: uuid.UUID
    model_id: uuid.UUID
    model_version_id: uuid.UUID
    model_release_id: uuid.UUID
    project_id: uuid.UUID
    project_branch_id: uuid.UUID | None
    serving_profile_id: uuid.UUID
    channel: str
    status: str
    phase: str
    progress: dict[str, Any]
    provider: str
    region: str
    min_replicas: int
    max_replicas: int
    accrued_cost_microusd: int
    actual_cost_microusd: int | None
    cost_currency: str
    cost_reconciliation_status: str
    cancel_requested_at: datetime | None
    provisioned_at: datetime | None
    stopped_at: datetime | None
    terminal_error_code: str | None
    terminal_error_message: str | None
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class ModelInferenceCreate(BaseModel):
    rows: list[dict[str, Any]] = Field(min_length=1, max_length=100_000)


class ModelInferenceRead(BaseModel):
    request_id: uuid.UUID
    deployment_id: uuid.UUID
    model_version_id: uuid.UUID
    status: str
    predictions: list[dict[str, Any]]
    telemetry: dict[str, Any]
    accrued_cost_microusd: int
    input_sha256: str
    output_sha256: str


class ModelInferenceStatus(BaseModel):
    request_id: uuid.UUID
    deployment_id: uuid.UUID
    model_version_id: uuid.UUID
    input_sha256: str
    status: str
    phase: str
    route: str | None
    fallback_reason: str | None
    runner_name: str | None
    row_count: int
    created_at: datetime
    started_at: datetime | None
    completed_at: datetime | None
    cancel_requested: bool
    error_code: str | None
    error_message: str | None
