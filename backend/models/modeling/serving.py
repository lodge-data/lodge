"""Scale-to-zero model deployment, request evidence, and serving policy records."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import BigInteger, CheckConstraint, Column, DateTime, ForeignKey, Index, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel, UniqueConstraint

from backend.models.base import ProjectBranchMixin, TenantMixin, TimestampMixin, UUIDMixin


class ModelServingProfile(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    """Administrator-approved Azure Container Apps Consumption shape."""

    __tablename__ = "model_serving_profiles"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "name",
            name="uq_model_serving_profiles_tenant_name",
            postgresql_nulls_not_distinct=True,
        ),
        CheckConstraint("cpu_millicores BETWEEN 250 AND 24000", name="ck_serving_profile_cpu"),
        CheckConstraint("memory_mib BETWEEN 512 AND 220000", name="ck_serving_profile_memory"),
        CheckConstraint(
            "runtime_kind IN ('builtin_tabular','lodge_m1_extractor','lodge_m2_encoder',"
            "'lodge_m3_resolver')",
            name="ck_serving_profile_runtime_kind",
        ),
        CheckConstraint("max_replicas BETWEEN 1 AND 100", name="ck_serving_profile_replicas"),
        CheckConstraint(
            "concurrent_requests BETWEEN 1 AND 1000",
            name="ck_serving_profile_concurrency",
        ),
        CheckConstraint(
            "request_timeout_seconds BETWEEN 1 AND 300",
            name="ck_serving_profile_timeout",
        ),
        CheckConstraint("max_request_rows BETWEEN 1 AND 100000", name="ck_serving_profile_rows"),
        CheckConstraint(
            "max_request_bytes BETWEEN 1024 AND 104857600",
            name="ck_serving_profile_bytes",
        ),
        CheckConstraint(
            "cpu_rate_microusd_per_second >= 0 AND "
            "memory_gib_rate_microusd_per_second >= 0 AND "
            "gpu_rate_microusd_per_second >= 0",
            name="ck_serving_profile_rates",
        ),
    )

    name: str = Field(max_length=128)
    display_name: str = Field(max_length=256)
    provider: str = Field(default="azure_container_apps", max_length=64)
    region: str = Field(max_length=64)
    runtime_kind: str = Field(default="builtin_tabular", max_length=64)
    workload_profile_name: str = Field(default="Consumption", max_length=128)
    accelerator_name: Optional[str] = Field(default=None, max_length=128)
    accelerator_count: int = Field(default=0, ge=0, le=8)
    accelerator_memory_mib: int = Field(default=0, ge=0, le=1_048_576)
    cpu_millicores: int = Field(ge=250, le=24000)
    memory_mib: int = Field(ge=512, le=220000)
    max_replicas: int = Field(default=3, ge=1, le=100)
    concurrent_requests: int = Field(default=10, ge=1, le=1000)
    request_timeout_seconds: int = Field(default=60, ge=1, le=300)
    max_request_rows: int = Field(default=1000, ge=1, le=100000)
    max_request_bytes: int = Field(default=1_048_576, ge=1024, le=104_857_600)
    cpu_rate_microusd_per_second: int = Field(
        default=0, sa_column=Column(BigInteger, nullable=False)
    )
    memory_gib_rate_microusd_per_second: int = Field(
        default=0, sa_column=Column(BigInteger, nullable=False)
    )
    gpu_rate_microusd_per_second: int = Field(
        default=0, sa_column=Column(BigInteger, nullable=False)
    )
    rate_source: str = Field(default="configured", max_length=64)
    rate_updated_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True))
    )
    enabled: bool = Field(default=True, sa_column_kwargs={"nullable": False})
    created_by: uuid.UUID = Field(
        sa_column=Column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    )


class ModelInferencePolicy(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    """Fail-closed budget, region, deployment, rate, and concurrency policy."""

    __tablename__ = "model_inference_policies"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "project_id",
            name="uq_model_inference_policies_scope",
            postgresql_nulls_not_distinct=True,
        ),
        CheckConstraint("monthly_budget_microusd >= 0", name="ck_inference_policy_budget"),
        CheckConstraint("per_request_limit_microusd >= 0", name="ck_inference_policy_request"),
        CheckConstraint(
            "max_active_deployments BETWEEN 1 AND 1000",
            name="ck_inference_policy_deployments",
        ),
        CheckConstraint(
            "max_concurrent_requests BETWEEN 1 AND 10000",
            name="ck_inference_policy_concurrency",
        ),
        CheckConstraint(
            "max_requests_per_minute BETWEEN 1 AND 1000000",
            name="ck_inference_policy_rpm",
        ),
        CheckConstraint(
            "max_requests_per_day BETWEEN 1 AND 100000000",
            name="ck_inference_policy_daily",
        ),
    )

    project_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), index=True),
    )
    monthly_budget_microusd: int = Field(sa_column=Column(BigInteger, nullable=False))
    per_request_limit_microusd: int = Field(sa_column=Column(BigInteger, nullable=False))
    max_active_deployments: int = Field(default=10, ge=1, le=1000)
    max_concurrent_requests: int = Field(default=20, ge=1, le=10000)
    max_requests_per_minute: int = Field(default=120, ge=1, le=1_000_000)
    max_requests_per_day: int = Field(default=100_000, ge=1, le=100_000_000)
    allowed_profile_ids: list[str] = Field(sa_column=Column(JSONB, nullable=False))
    allowed_regions: list[str] = Field(sa_column=Column(JSONB, nullable=False))
    enabled: bool = Field(default=True, sa_column_kwargs={"nullable": False})
    updated_by: uuid.UUID = Field(
        sa_column=Column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    )


class ModelDeployment(
    UUIDMixin,
    TimestampMixin,
    TenantMixin,
    ProjectBranchMixin,
    SQLModel,
    table=True,
):
    """Durable desired and observed state for one released live model."""

    __tablename__ = "model_deployments"
    __table_args__ = (
        CheckConstraint(
            "status IN ('queued','provisioning','ready','stopping','stopped','failed')",
            name="ck_model_deployments_status",
        ),
        CheckConstraint("min_replicas = 0", name="ck_model_deployments_scale_zero"),
        CheckConstraint("max_replicas BETWEEN 1 AND 100", name="ck_model_deployments_replicas"),
        CheckConstraint("accrued_cost_microusd >= 0", name="ck_model_deployments_accrued"),
        CheckConstraint(
            "actual_cost_microusd IS NULL OR actual_cost_microusd >= 0",
            name="ck_model_deployments_actual",
        ),
        Index(
            "uq_model_deployments_active_channel",
            "model_id",
            "channel",
            "project_branch_id",
            unique=True,
            postgresql_where=text("status IN ('queued','provisioning','ready','stopping')"),
            postgresql_nulls_not_distinct=True,
        ),
        Index("ix_model_deployments_project_status", "tenant_id", "project_id", "status"),
        Index(
            "ix_model_deployments_cost_due",
            "cost_next_attempt_at",
            postgresql_where=text("cost_reconciliation_status = 'pending'"),
        ),
        Index(
            "ix_model_deployments_lifecycle_due",
            "lifecycle_next_at",
            # Equalities, not IN: row security cannot use an index whose predicate
            # renders as an array comparison (backend.core.db.tenant_policies).
            postgresql_where=text(
                "status = 'queued' OR status = 'provisioning' OR status = 'stopping'"
            ),
        ),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    )
    model_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("model_assets.id", ondelete="CASCADE"), nullable=False, index=True
        )
    )
    model_version_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("model_versions.id", ondelete="RESTRICT"), nullable=False)
    )
    model_release_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("model_releases.id", ondelete="RESTRICT"), nullable=False)
    )
    serving_profile_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("model_serving_profiles.id", ondelete="RESTRICT"), nullable=False
        )
    )
    inference_policy_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("model_inference_policies.id", ondelete="RESTRICT"), nullable=False
        )
    )
    channel: str = Field(max_length=64)
    status: str = Field(default="queued", max_length=32, index=True)
    phase: str = Field(default="admitted", max_length=64)
    progress: dict[str, Any] = Field(
        default_factory=dict, sa_column=Column(JSONB, nullable=False, server_default="{}")
    )
    provider: str = Field(default="azure_container_apps", max_length=64)
    provider_resource_id: Optional[str] = Field(default=None, max_length=2048)
    provider_app_name: str = Field(max_length=64)
    provider_fqdn: Optional[str] = Field(default=None, max_length=512)
    region: str = Field(max_length=64)
    min_replicas: int = Field(default=0)
    max_replicas: int = Field(ge=1, le=100)
    serving_manifest_key: str = Field(max_length=1024)
    serving_manifest_sha256: str = Field(max_length=64)
    accrued_cost_microusd: int = Field(default=0, sa_column=Column(BigInteger, nullable=False))
    actual_cost_microusd: Optional[int] = Field(default=None, sa_column=Column(BigInteger))
    cost_currency: str = Field(default="USD", max_length=3)
    cost_reconciliation_status: str = Field(default="pending", max_length=32)
    #: When the recovery sweep may dispatch the next Azure cost query. Set when
    #: the deployment stops; NULL while live and once reconciliation ends. See
    #: ``backend.modules.modeling.cost_reconciliation``.
    cost_next_attempt_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True))
    )
    #: When the recovery sweep may next dispatch provisioning, an Azure status
    #: check or the stop. NULL on a queued, provisioning or stopping deployment
    #: means due now. See ``backend.modules.modeling.lifecycle_lanes``.
    lifecycle_next_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True))
    )
    #: Token of the one dispatched message or running attempt that may act on
    #: the deployment; NULL while nothing holds it.
    lifecycle_claim_token: Optional[str] = Field(default=None, max_length=32)
    requested_by: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=True),
    )
    cancel_requested_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True), index=True)
    )
    provisioned_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True))
    )
    stopped_at: Optional[datetime] = Field(default=None, sa_column=Column(DateTime(timezone=True)))
    terminal_error_code: Optional[str] = Field(default=None, max_length=128)
    terminal_error_message: Optional[str] = Field(default=None, sa_column=Column(Text))


class ModelInferenceRequest(
    UUIDMixin,
    TimestampMixin,
    TenantMixin,
    ProjectBranchMixin,
    SQLModel,
    table=True,
):
    """Complete durable evidence and telemetry for one synchronous inference call."""

    __tablename__ = "model_inference_requests"
    __table_args__ = (
        # A branch may request inference from a Main deployment, so each scope
        # keys its own requests; Main's NULL label is one namespace.
        UniqueConstraint(
            "deployment_id",
            "project_branch_id",
            "idempotency_key",
            name="uq_model_inference_request_idempotency",
            postgresql_nulls_not_distinct=True,
        ),
        CheckConstraint(
            "status IN ('admitted','running','succeeded','failed')",
            name="ck_model_inference_requests_status",
        ),
        CheckConstraint("row_count > 0", name="ck_model_inference_requests_rows"),
        CheckConstraint("request_size_bytes > 0", name="ck_model_inference_requests_size"),
        CheckConstraint("accrued_cost_microusd >= 0", name="ck_model_inference_requests_cost"),
        Index("ix_model_inference_requests_deployment_time", "deployment_id", "created_at"),
        Index("ix_model_inference_requests_project_time", "project_id", "created_at"),
    )

    deployment_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("model_deployments.id", ondelete="CASCADE"), nullable=False, index=True
        )
    )
    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    )
    model_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("model_assets.id", ondelete="CASCADE"), nullable=False, index=True
        )
    )
    model_version_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("model_versions.id", ondelete="RESTRICT"), nullable=False)
    )
    requested_by: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=True),
    )
    idempotency_key: str = Field(max_length=128)
    status: str = Field(default="admitted", max_length=32, index=True)
    row_count: int = Field(gt=0)
    request_size_bytes: int = Field(gt=0)
    input_object_key: str = Field(max_length=1024)
    input_sha256: str = Field(max_length=64)
    routing_state: dict[str, Any] = Field(
        default_factory=dict, sa_column=Column(JSONB, nullable=False, server_default="{}")
    )
    output_object_key: Optional[str] = Field(default=None, max_length=1024)
    output_sha256: Optional[str] = Field(default=None, max_length=64)
    output_size_bytes: Optional[int] = Field(default=None, sa_column=Column(BigInteger))
    provider_request_id: Optional[str] = Field(default=None, max_length=256)
    latency_ms: Optional[int] = Field(default=None, ge=0)
    model_inference_ms: Optional[float] = Field(default=None, ge=0)
    model_load_ms: Optional[float] = Field(default=None, ge=0)
    cold_start: Optional[bool] = Field(default=None)
    accrued_cost_microusd: int = Field(default=0, sa_column=Column(BigInteger, nullable=False))
    started_at: Optional[datetime] = Field(default=None, sa_column=Column(DateTime(timezone=True)))
    completed_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True), index=True)
    )
    terminal_error_code: Optional[str] = Field(default=None, max_length=128)
    terminal_error_message: Optional[str] = Field(default=None, sa_column=Column(Text))


class ModelDeploymentTelemetrySample(
    UUIDMixin,
    TenantMixin,
    ProjectBranchMixin,
    SQLModel,
    table=True,
):
    """Append-only Azure control-plane and aggregate billing observations."""

    __tablename__ = "model_deployment_telemetry_samples"
    __table_args__ = (
        CheckConstraint(
            "billed_cost_microusd IS NULL OR billed_cost_microusd >= 0",
            name="ck_model_deployment_telemetry_cost",
        ),
        Index(
            "ix_model_deployment_telemetry_time",
            "deployment_id",
            "observed_at",
        ),
    )

    deployment_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("model_deployments.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        )
    )
    provider_sample_id: str = Field(max_length=256)
    observed_at: datetime = Field(sa_column=Column(DateTime(timezone=True), nullable=False))
    provider_status: str = Field(max_length=64)
    billed_cost_microusd: Optional[int] = Field(default=None, sa_column=Column(BigInteger))
    metrics: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
