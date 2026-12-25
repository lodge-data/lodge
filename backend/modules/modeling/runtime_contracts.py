"""Public contracts for the governed model runtime catalog."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, model_validator


class ModelRuntimeOptionRead(BaseModel):
    id: uuid.UUID
    workload: Literal["job", "online_inference"]
    display_name: str
    provider: str
    region: str
    hardware_name: str
    accelerator_name: str | None
    accelerator_count: int
    accelerator_memory_mib: int
    cpu_cores: float
    memory_mib: int | None
    pricing_unit: Literal["instance_hour", "active_replica_hour"]
    estimated_hourly_rate_microusd: int | None
    rate_source: str | None
    rate_updated_at: datetime | None
    availability: Literal["available", "checked_at_launch"]
    availability_detail: str
    compatible: bool
    compatibility_detail: str
    default_scope: Literal["model", "project", "tenant"] | None


class ModelRuntimeDefaultsRead(BaseModel):
    compute_profile_id: uuid.UUID | None
    compute_scope: Literal["model", "project", "tenant"] | None
    serving_profile_id: uuid.UUID | None
    serving_scope: Literal["model", "project", "tenant"] | None


class ModelRuntimeCatalogRead(BaseModel):
    defaults: ModelRuntimeDefaultsRead
    runtimes: list[ModelRuntimeOptionRead]


class ModelRuntimeDefaultsWrite(BaseModel):
    model_id: uuid.UUID | None = None
    compute_profile_id: uuid.UUID | None = None
    serving_profile_id: uuid.UUID | None = None

    @model_validator(mode="after")
    def _require_a_default(self) -> "ModelRuntimeDefaultsWrite":
        if self.compute_profile_id is None and self.serving_profile_id is None:
            raise ValueError("choose at least one runtime default")
        return self


class TenantModelRuntimeDefaultsWrite(BaseModel):
    compute_profile_id: uuid.UUID | None = None
    serving_profile_id: uuid.UUID | None = None

    @model_validator(mode="after")
    def _require_a_default(self) -> "TenantModelRuntimeDefaultsWrite":
        if self.compute_profile_id is None and self.serving_profile_id is None:
            raise ValueError("choose at least one runtime default")
        return self


__all__ = [
    "ModelRuntimeCatalogRead",
    "ModelRuntimeDefaultsRead",
    "ModelRuntimeDefaultsWrite",
    "ModelRuntimeOptionRead",
    "TenantModelRuntimeDefaultsWrite",
]
