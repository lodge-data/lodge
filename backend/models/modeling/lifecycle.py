"""Durable identities, hashes, policy decisions, costs, and provider state.

Large artifacts and complete row-level evidence live in object storage.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import BigInteger, CheckConstraint, Column, DateTime, ForeignKey, Index, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel, UniqueConstraint

from backend.models.base import (
    ArchiveMixin,
    ProjectBranchMixin,
    TenantMixin,
    TimestampMixin,
    UUIDMixin,
)
from backend.models.modeling.lifecycle_enums import (
    ModelComputeProvider,
    ModelComputeTier,
    ModelRunStatus,
    ModelVersionSource,
    ModelVersionState,
)


class ModelAsset(
    UUIDMixin,
    TimestampMixin,
    TenantMixin,
    ProjectBranchMixin,
    ArchiveMixin,
    SQLModel,
    table=True,
):
    """Stable project-owned modeling problem and typed inference contract."""

    __tablename__ = "model_assets"
    __table_args__ = (
        Index(
            "uq_model_assets_project_name_active",
            "project_id",
            "name",
            "project_branch_id",
            unique=True,
            postgresql_where=text("archived_at IS NULL"),
            postgresql_nulls_not_distinct=True,
        ),
        CheckConstraint(
            "task_type IN ('classification','regression','video_events')",
            name="ck_model_assets_task_type",
        ),
        CheckConstraint(
            "task_type = 'video_events' OR target_column IS NOT NULL",
            name="ck_model_assets_target_column",
        ),
        Index("ix_model_assets_project", "tenant_id", "project_id"),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    )
    name: str = Field(max_length=256)
    description: Optional[str] = Field(default=None, sa_column=Column(Text))
    task_type: str = Field(max_length=32)
    #: The predicted column of a tabular model; a video events model has none.
    target_column: Optional[str] = Field(default=None, max_length=256)
    entity_key_column: Optional[str] = Field(default=None, max_length=256)
    event_time_column: Optional[str] = Field(default=None, max_length=256)
    input_schema: dict[str, Any] = Field(sa_column=Column(JSONB, nullable=False))
    output_schema: dict[str, Any] = Field(sa_column=Column(JSONB, nullable=False))
    training_spec: dict[str, Any] = Field(sa_column=Column(JSONB, nullable=False))
    release_policy: dict[str, Any] = Field(sa_column=Column(JSONB, nullable=False))
    config_version: int = Field(default=1, ge=1, sa_column_kwargs={"nullable": False})
    #: The editable source a video events model is developed from. Every revision is an immutable
    #: object in model storage (``modules.modeling.source_draft``); the row keeps the head's number
    #: and content hash. Revision 0 means no draft.
    source_sha256: Optional[str] = Field(default=None, max_length=64)
    source_revision: int = Field(
        default=0, sa_column_kwargs={"nullable": False, "server_default": text("0")}
    )
    created_by: uuid.UUID = Field(
        sa_column=Column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True)
    )
    updated_by: uuid.UUID = Field(
        sa_column=Column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True)
    )


class ModelComputeProfile(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    """Approved execution shape and price ceiling (Azure ML, or a self-hosted runner label)."""

    __tablename__ = "model_compute_profiles"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "name",
            name="uq_model_compute_profiles_tenant_name",
            postgresql_nulls_not_distinct=True,
        ),
        CheckConstraint(
            "provider IN ('azure_ml_serverless','self_hosted')",
            name="ck_model_compute_profiles_provider",
        ),
        CheckConstraint("tier IN ('standard','spot')", name="ck_model_compute_profiles_tier"),
        CheckConstraint(
            "max_instances BETWEEN 1 AND 64", name="ck_model_compute_profiles_instances"
        ),
        CheckConstraint(
            "max_runtime_seconds BETWEEN 60 AND 604800",
            name="ck_model_compute_profiles_runtime",
        ),
        CheckConstraint(
            "hourly_rate_microusd > 0",
            name="ck_model_compute_profiles_hourly_rate",
        ),
        CheckConstraint(
            "cores_per_instance BETWEEN 1 AND 1024",
            name="ck_model_compute_profiles_cores",
        ),
        CheckConstraint(
            "runner_kind IN ('builtin_tabular','approved_custom')",
            name="ck_model_compute_profiles_runner_kind",
        ),
    )

    name: str = Field(max_length=128)
    display_name: str = Field(max_length=256)
    provider: str = Field(default=ModelComputeProvider.AZURE_ML_SERVERLESS.value, max_length=64)
    region: str = Field(max_length=64)
    instance_type: str = Field(max_length=128)
    quota_name: str = Field(max_length=256)
    cores_per_instance: int = Field(ge=1, le=1024)
    tier: str = Field(default=ModelComputeTier.STANDARD.value, max_length=16)
    gpu_count_per_instance: int = Field(default=0, ge=0, le=8)
    max_instances: int = Field(default=1, ge=1, le=64)
    max_runtime_seconds: int = Field(default=3600, ge=60, le=604800)
    hourly_rate_microusd: int = Field(sa_column=Column(BigInteger, nullable=False))
    environment_id: str = Field(max_length=2048)
    code_id: str = Field(max_length=2048)
    runner_kind: str = Field(default="builtin_tabular", max_length=32)
    runner_module: str = Field(default="lodge_model_runner", max_length=256)
    enabled: bool = Field(
        default=True,
        sa_column_kwargs={"nullable": False, "server_default": text("true")},
    )
    created_by: uuid.UUID = Field(
        sa_column=Column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    )


class ModelComputePolicy(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    """Fail-closed tenant or project budget and concurrency admission policy."""

    __tablename__ = "model_compute_policies"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "project_id",
            name="uq_model_compute_policies_scope",
            postgresql_nulls_not_distinct=True,
        ),
        CheckConstraint("monthly_budget_microusd >= 0", name="ck_model_compute_policy_budget"),
        CheckConstraint("per_run_limit_microusd >= 0", name="ck_model_compute_policy_run_limit"),
        CheckConstraint(
            "max_concurrent_runs BETWEEN 1 AND 1024",
            name="ck_model_compute_policy_concurrency",
        ),
        CheckConstraint(
            "max_concurrent_gpu_runs BETWEEN 0 AND max_concurrent_runs",
            name="ck_model_compute_policy_gpu_concurrency",
        ),
    )

    project_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=True, index=True),
    )
    monthly_budget_microusd: int = Field(sa_column=Column(BigInteger, nullable=False))
    per_run_limit_microusd: int = Field(sa_column=Column(BigInteger, nullable=False))
    max_concurrent_runs: int = Field(default=1, ge=1, le=1024)
    max_concurrent_gpu_runs: int = Field(default=0, ge=0, le=1024)
    allowed_profile_ids: list[str] = Field(sa_column=Column(JSONB, nullable=False))
    allowed_regions: list[str] = Field(sa_column=Column(JSONB, nullable=False))
    enabled: bool = Field(
        default=True,
        sa_column_kwargs={"nullable": False, "server_default": text("true")},
    )
    updated_by: uuid.UUID = Field(
        sa_column=Column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    )


class ModelRun(
    UUIDMixin,
    TimestampMixin,
    TenantMixin,
    ProjectBranchMixin,
    SQLModel,
    table=True,
):
    """One immutable-spec, worker-backed train, evaluation, or prediction run."""

    __tablename__ = "model_runs"
    __table_args__ = (
        CheckConstraint(
            "run_kind IN ('train','evaluate','batch_predict')",
            name="ck_model_runs_kind",
        ),
        CheckConstraint(
            "status IN ('queued','provisioning','running','cancelling',"
            "'succeeded','failed','cancelled')",
            name="ck_model_runs_status",
        ),
        CheckConstraint(
            "provider IN ('azure_ml_serverless','self_hosted')",
            name="ck_model_runs_provider",
        ),
        CheckConstraint("requested_instances BETWEEN 1 AND 64", name="ck_model_runs_instances"),
        CheckConstraint("max_runtime_seconds BETWEEN 60 AND 604800", name="ck_model_runs_runtime"),
        CheckConstraint("reserved_cost_microusd >= 0", name="ck_model_runs_reserved_cost"),
        CheckConstraint(
            "actual_cost_microusd IS NULL OR actual_cost_microusd >= 0",
            name="ck_model_runs_actual_cost",
        ),
        CheckConstraint("accrued_cost_microusd >= 0", name="ck_model_runs_accrued_cost"),
        CheckConstraint(
            "cost_reconciliation_status IN "
            "('reserved','pending','reconciled','not_incurred','unattributed','error')",
            name="ck_model_runs_cost_reconciliation",
        ),
        Index("ix_model_runs_model_created", "model_id", "created_at"),
        Index("ix_model_runs_active", "tenant_id", "project_id", "status"),
        Index("ix_model_runs_provider_job", "provider", "provider_job_id"),
        Index(
            "ix_model_runs_cost_due",
            "cost_next_attempt_at",
            postgresql_where=text("cost_reconciliation_status = 'pending'"),
        ),
        Index(
            "ix_model_runs_lifecycle_due",
            "lifecycle_next_at",
            # Equalities, not IN: row security cannot use an index whose predicate
            # renders as an array comparison (backend.core.db.tenant_policies).
            postgresql_where=text(
                "status = 'queued' OR status = 'provisioning' "
                "OR status = 'running' OR status = 'cancelling'"
            ),
        ),
    )

    model_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("model_assets.id", ondelete="CASCADE"), nullable=False, index=True
        )
    )
    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    )
    run_kind: str = Field(max_length=32)
    status: str = Field(default=ModelRunStatus.QUEUED.value, max_length=32, index=True)
    phase: str = Field(default="admitted", max_length=64)
    progress: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    compute_profile_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("model_compute_profiles.id", ondelete="RESTRICT"),
            nullable=False,
            index=True,
        )
    )
    requested_instances: int = Field(default=1, ge=1, le=64)
    max_runtime_seconds: int = Field(ge=60, le=604800)
    provider: str = Field(max_length=64)
    provider_job_id: Optional[str] = Field(default=None, max_length=256)
    provider_state: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    input_bindings: list[dict[str, Any]] = Field(sa_column=Column(JSONB, nullable=False))
    run_spec: dict[str, Any] = Field(sa_column=Column(JSONB, nullable=False))
    input_manifest_key: str = Field(max_length=1024)
    input_manifest_sha256: str = Field(max_length=64)
    output_prefix: str = Field(max_length=1024)
    source_model_version_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey(
                "model_versions.id",
                name="fk_model_runs_source_model_version_id",
                ondelete="RESTRICT",
                use_alter=True,
            ),
            nullable=True,
        ),
    )
    output_model_version_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey(
                "model_versions.id",
                name="fk_model_runs_output_model_version_id",
                ondelete="SET NULL",
                use_alter=True,
            ),
            index=True,
        ),
    )
    output_datatable_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("data_tables.id", ondelete="SET NULL"), index=True),
    )
    reserved_cost_microusd: int = Field(sa_column=Column(BigInteger, nullable=False))
    accrued_cost_microusd: int = Field(default=0, sa_column=Column(BigInteger, nullable=False))
    actual_cost_microusd: Optional[int] = Field(default=None, sa_column=Column(BigInteger))
    cost_currency: str = Field(default="USD", max_length=3)
    cost_reconciliation_status: str = Field(default="reserved", max_length=32)
    cost_reconciliation_attempts: int = Field(default=0, ge=0)
    #: When the recovery sweep may dispatch the next Azure cost query. Set when
    #: the run completes; NULL once reconciliation ends. See
    #: ``backend.modules.modeling.cost_reconciliation``.
    cost_next_attempt_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True))
    )
    cost_reconciled_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True))
    )
    #: When the recovery sweep may next dispatch the run's submission or Azure
    #: status check. NULL on an active run means due now. See
    #: ``backend.modules.modeling.lifecycle_lanes``.
    lifecycle_next_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True))
    )
    #: Token of the one dispatched message or running attempt that may act on
    #: the run; NULL while nothing holds it.
    lifecycle_claim_token: Optional[str] = Field(default=None, max_length=32)
    requested_by: uuid.UUID = Field(
        sa_column=Column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True)
    )
    admitted_at: datetime = Field(sa_column=Column(DateTime(timezone=True), nullable=False))
    started_at: Optional[datetime] = Field(default=None, sa_column=Column(DateTime(timezone=True)))
    completed_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True))
    )
    cancel_requested_at: Optional[datetime] = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), index=True),
    )
    terminal_error_code: Optional[str] = Field(default=None, max_length=128)
    terminal_error_message: Optional[str] = Field(default=None, sa_column=Column(Text))
    result_manifest_key: Optional[str] = Field(default=None, max_length=1024)
    result_manifest_sha256: Optional[str] = Field(default=None, max_length=64)
    #: What the run measured, for display beside the run (``{"metrics": {...}}``). The result
    #: manifest named above stays the evidence an approval is judged on.
    result_summary: Optional[dict[str, Any]] = Field(
        default=None, sa_column=Column(JSONB, nullable=True)
    )

    @property
    def source_draft_revision(self) -> int | None:
        """The revision of the model's draft source this run laid over its version, if any."""
        overlay = (self.run_spec or {}).get("source_overlay")
        return overlay.get("draft_revision") if isinstance(overlay, dict) else None


class ModelVersion(
    UUIDMixin,
    TimestampMixin,
    TenantMixin,
    ProjectBranchMixin,
    SQLModel,
    table=True,
):
    """Immutable, content-addressed trained model artifact."""

    __tablename__ = "model_versions"
    __table_args__ = (
        UniqueConstraint(
            "model_id",
            "version",
            "project_branch_id",
            name="uq_model_versions_number",
            postgresql_nulls_not_distinct=True,
        ),
        CheckConstraint(
            "state IN ('candidate','approved','retired')",
            name="ck_model_versions_state",
        ),
        CheckConstraint(
            "runtime_kind IN ('builtin_tabular','approved_custom')",
            name="ck_model_versions_runtime_kind",
        ),
        CheckConstraint(
            "source_kind IN ('training_run','managed_import','uploaded_artifact')",
            name="ck_model_versions_source_kind",
        ),
        CheckConstraint(
            "(source_kind = 'training_run' AND training_run_id IS NOT NULL) OR "
            "(source_kind IN ('managed_import','uploaded_artifact') AND training_run_id IS NULL)",
            name="ck_model_versions_source_run",
        ),
        CheckConstraint(
            "source_kind = 'uploaded_artifact' OR "
            "(environment_lock_key IS NOT NULL AND environment_lock_sha256 IS NOT NULL) OR "
            "(source_kind = 'training_run' AND jsonb_exists(training_summary, 'bundle'))",
            name="ck_model_versions_environment_lock",
        ),
        CheckConstraint(
            "source_kind <> 'uploaded_artifact' OR state <> 'approved' OR "
            "(approval_note IS NOT NULL AND approved_by IS NOT NULL AND approved_at IS NOT NULL)",
            name="ck_model_versions_artifact_approval",
        ),
        CheckConstraint("artifact_size_bytes >= 0", name="ck_model_versions_artifact_size"),
        Index("ix_model_versions_model_state", "model_id", "state", "created_at"),
    )

    model_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("model_assets.id", ondelete="CASCADE"), nullable=False, index=True
        )
    )
    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    )
    version: int = Field(ge=1)
    state: str = Field(default=ModelVersionState.CANDIDATE.value, max_length=32)
    runtime_kind: str = Field(default="builtin_tabular", max_length=32)
    source_kind: str = Field(default=ModelVersionSource.TRAINING_RUN.value, max_length=32)
    training_run_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("model_runs.id", ondelete="RESTRICT"), nullable=True, unique=True
        ),
    )
    artifact_key: str = Field(max_length=1024)
    artifact_sha256: str = Field(max_length=64, index=True)
    artifact_size_bytes: int = Field(sa_column=Column(BigInteger, nullable=False))
    manifest_key: str = Field(max_length=1024)
    manifest_sha256: str = Field(max_length=64)
    #: Absent for an uploaded code bundle: its runner label's environment executes it.
    environment_lock_key: Optional[str] = Field(default=None, max_length=1024)
    environment_lock_sha256: Optional[str] = Field(default=None, max_length=64)
    input_schema: dict[str, Any] = Field(sa_column=Column(JSONB, nullable=False))
    output_schema: dict[str, Any] = Field(sa_column=Column(JSONB, nullable=False))
    metrics_summary: dict[str, Any] = Field(sa_column=Column(JSONB, nullable=False))
    # The runner's report of the algorithm it resolved and the parameters it used.
    training_summary: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default=text("'{}'::jsonb")),
    )
    created_by: uuid.UUID = Field(
        sa_column=Column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    )
    approved_by: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=True),
    )
    approval_evaluation_run_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("model_runs.id", ondelete="RESTRICT"), nullable=True),
    )
    approved_at: Optional[datetime] = Field(default=None, sa_column=Column(DateTime(timezone=True)))
    #: Why an approver accepted an uploaded artifact that has no evaluation run.
    approval_note: Optional[str] = Field(default=None, sa_column=Column(Text))
    retired_at: Optional[datetime] = Field(default=None, sa_column=Column(DateTime(timezone=True)))


class ModelRelease(
    UUIDMixin,
    TimestampMixin,
    TenantMixin,
    ProjectBranchMixin,
    SQLModel,
    table=True,
):
    """Release-channel history; one row remains active per model and channel."""

    __tablename__ = "model_releases"
    __table_args__ = (
        Index(
            "uq_model_releases_active_channel",
            "model_id",
            "channel",
            "project_branch_id",
            unique=True,
            postgresql_where=text("superseded_at IS NULL"),
            postgresql_nulls_not_distinct=True,
        ),
        Index("ix_model_releases_version", "model_version_id", "released_at"),
    )

    model_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("model_assets.id", ondelete="CASCADE"), nullable=False, index=True
        )
    )
    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    )
    model_version_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("model_versions.id", ondelete="RESTRICT"), nullable=False)
    )
    channel: str = Field(max_length=64)
    released_by: uuid.UUID = Field(
        sa_column=Column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    )
    released_at: datetime = Field(sa_column=Column(DateTime(timezone=True), nullable=False))
    superseded_at: Optional[datetime] = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
