"""Managed pipeline run, backfill, and audit table models."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import CheckConstraint, Column, DateTime, ForeignKey, Index, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel, UniqueConstraint

from backend.core.auth.api_key_origin import register_api_key_origin
from backend.models.base import ProjectBranchMixin, TenantMixin, TimestampMixin, UUIDMixin
from backend.models.pipelines.enums import (
    ManagedPipelineBackfillStatus,
    ManagedPipelineRunStatus,
    ManagedPipelineWritebackStatus,
)


class ManagedPipelineRun(
    UUIDMixin,
    TimestampMixin,
    TenantMixin,
    SQLModel,
    table=True,
):
    """Append-only run record for a managed pipeline definition version."""

    __tablename__ = "managed_pipeline_runs"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "project_id",
            "project_branch_id",
            "run_key",
            name="uq_managed_pipeline_run_key",
            postgresql_nulls_not_distinct=True,
        ),
        CheckConstraint(
            "status IN ('pending','running','awaiting_approval','succeeded',"
            "'failed','blocked','cancelled','skipped')",
            name="ck_managed_pipeline_run_status",
        ),
        Index("ix_managed_pipeline_runs_definition", "definition_id", "created_at"),
        Index("ix_managed_pipeline_runs_project", "tenant_id", "project_id", "created_at"),
        Index("ix_managed_pipeline_runs_status", "tenant_id", "status"),
    )

    definition_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("managed_pipeline_definitions.id", ondelete="RESTRICT"),
            nullable=False,
            index=True,
        ),
    )
    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True),
    )
    trigger_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("managed_pipeline_triggers.id", ondelete="SET NULL"),
            nullable=True,
            index=True,
        ),
    )
    project_branch_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("project_branches.id", ondelete="CASCADE"),
            nullable=True,
            index=True,
        ),
    )
    run_key: str = Field(max_length=256)
    definition_version: int = Field(sa_column_kwargs={"nullable": False})
    trigger_reason: str = Field(max_length=128)
    status: str = Field(default=ManagedPipelineRunStatus.PENDING.value, max_length=32)
    actor_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
    )
    service_identity: Optional[str] = Field(default=None, max_length=128)
    input_fingerprints: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    output_assets: list[dict[str, Any]] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False, server_default="[]"),
    )
    aggregate_counts: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    terminal_error_summary: Optional[str] = Field(default=None, sa_column=Column(Text))
    started_at: Optional[datetime] = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    completed_at: Optional[datetime] = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    # API keys this row's work traces back to; see backend/core/auth/api_key_origin.py.
    origin_api_key_ids: list[str] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False, server_default=text("'[]'::jsonb")),
    )


register_api_key_origin(
    ManagedPipelineRun,
    content_columns=("status",),
)


class ManagedPipelineRunNode(
    UUIDMixin,
    TimestampMixin,
    TenantMixin,
    ProjectBranchMixin,
    SQLModel,
    table=True,
):
    """Per-node execution record for a managed-pipeline run."""

    __tablename__ = "managed_pipeline_run_nodes"
    __table_args__ = (
        UniqueConstraint(
            "run_id",
            "node_key",
            "project_branch_id",
            name="uq_managed_pipeline_run_node_key",
            postgresql_nulls_not_distinct=True,
        ),
        CheckConstraint(
            "status IN ('pending','running','awaiting_approval','succeeded',"
            "'failed','blocked','cancelled','skipped')",
            name="ck_managed_pipeline_run_node_status",
        ),
        Index("ix_managed_pipeline_run_nodes_run", "run_id"),
        Index("ix_managed_pipeline_run_nodes_node", "node_id"),
        Index("ix_managed_pipeline_run_nodes_status", "tenant_id", "status"),
    )

    run_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("managed_pipeline_runs.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
    )
    definition_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("managed_pipeline_definitions.id", ondelete="RESTRICT"),
            nullable=False,
            index=True,
        ),
    )
    node_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("managed_pipeline_nodes.id", ondelete="SET NULL"),
            nullable=True,
            index=True,
        ),
    )
    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True),
    )
    node_key: str = Field(max_length=128)
    node_type: str = Field(max_length=64)
    status: str = Field(default=ManagedPipelineRunStatus.PENDING.value, max_length=32)
    attempt_count: int = Field(default=0, sa_column_kwargs={"nullable": False})
    input_fingerprints: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    output_assets: list[dict[str, Any]] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False, server_default="[]"),
    )
    counts: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    error_samples: list[dict[str, Any]] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False, server_default="[]"),
    )
    skipped_reason: Optional[str] = Field(default=None, sa_column=Column(Text))
    started_at: Optional[datetime] = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    completed_at: Optional[datetime] = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )


class ManagedPipelineBackfill(
    UUIDMixin,
    TimestampMixin,
    TenantMixin,
    ProjectBranchMixin,
    SQLModel,
    table=True,
):
    """Operator-requested backfill over pinned targets or time windows."""

    __tablename__ = "managed_pipeline_backfills"
    __table_args__ = (
        CheckConstraint(
            "status IN ('requested','running','succeeded','failed','blocked','cancelled')",
            name="ck_managed_pipeline_backfill_status",
        ),
        Index("ix_managed_pipeline_backfills_definition", "definition_id", "created_at"),
        Index("ix_managed_pipeline_backfills_status", "tenant_id", "status"),
    )

    definition_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("managed_pipeline_definitions.id", ondelete="RESTRICT"),
            nullable=False,
            index=True,
        ),
    )
    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True),
    )
    requested_by: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
    )
    status: str = Field(default=ManagedPipelineBackfillStatus.REQUESTED.value, max_length=32)
    reason: Optional[str] = Field(default=None, sa_column=Column(Text))
    target_node_keys: list[str] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False, server_default="[]"),
    )
    window_start: Optional[datetime] = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    window_end: Optional[datetime] = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    input_reset_policy: str = Field(default="none", max_length=32)
    blast_radius: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    run_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("managed_pipeline_runs.id", ondelete="SET NULL"),
            nullable=True,
            index=True,
        ),
    )


class ManagedPipelineRunEvent(
    UUIDMixin,
    TimestampMixin,
    TenantMixin,
    ProjectBranchMixin,
    SQLModel,
    table=True,
):
    """Append-only audit of a managed-pipeline run's state transitions.

    Written by ``advance_pipeline_run`` and friends at run-level and
    per-node status transitions. Used by the streaming Pipelines UX to
    reconstruct the activity log for a historic run (the live view
    derives the same log client-side from snapshot deltas; persisted
    events are how a cold page-load on a finished run still sees the
    timeline). The table is intentionally NOT used as a queue or
    inbox -- the SSE stream still polls
    ``managed_pipeline_runs``/``_nodes`` directly. Events are an audit
    trail that survives the run's terminal write.
    """

    __tablename__ = "managed_pipeline_run_events"
    __table_args__ = (
        Index(
            "ix_managed_pipeline_run_events_run_emitted",
            "run_id",
            "emitted_at",
        ),
        Index(
            "ix_managed_pipeline_run_events_tenant_run",
            "tenant_id",
            "run_id",
        ),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
    )
    run_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("managed_pipeline_runs.id", ondelete="CASCADE"),
            nullable=False,
        ),
    )
    # Null for run-level events (``run.started`` etc.); set for any
    # ``node.*`` event so the UI can group lines under their node.
    node_key: Optional[str] = Field(default=None, max_length=128)
    kind: str = Field(max_length=32)
    payload: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    # Distinct from ``created_at`` (the row's write time) so callers can
    # backdate an event if the engine emits it after a status flip on
    # the underlying row. In practice ``emitted_at`` equals
    # ``created_at`` for every write; keeping the column lets us
    # backfill historical runs later without faking timestamps.
    emitted_at: datetime = Field(
        sa_column=Column(DateTime(timezone=True), nullable=False, index=True),
    )


class ManagedPipelineWritebackEffect(
    UUIDMixin,
    TimestampMixin,
    TenantMixin,
    ProjectBranchMixin,
    SQLModel,
    table=True,
):
    """Durable outbound effect created by executable pipeline writeback nodes."""

    __tablename__ = "managed_pipeline_writeback_effects"
    __table_args__ = (
        UniqueConstraint(
            "run_node_id",
            "effect_key",
            "target_kind",
            "target_id",
            "project_branch_id",
            name="uq_managed_pipeline_writeback_effect_key",
            postgresql_nulls_not_distinct=True,
        ),
        CheckConstraint(
            "status IN ("
            "'pending_review','approved','sending','sent','failed','poisoned','cancelled'"
            ")",
            name="ck_managed_pipeline_writeback_status",
        ),
        CheckConstraint(
            "target_kind IN ('notification','alert_channel','webhook_subscription',"
            "'email','connector_write')",
            name="ck_managed_pipeline_writeback_target_kind",
        ),
        Index("ix_managed_pipeline_writebacks_run", "run_id"),
        Index("ix_managed_pipeline_writebacks_project", "tenant_id", "project_id", "created_at"),
        Index("ix_managed_pipeline_writebacks_status", "tenant_id", "status", "updated_at"),
    )

    run_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("managed_pipeline_runs.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
    )
    run_node_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("managed_pipeline_run_nodes.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
    )
    definition_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("managed_pipeline_definitions.id", ondelete="RESTRICT"),
            nullable=False,
            index=True,
        ),
    )
    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True),
    )
    effect_key: str = Field(max_length=256)
    status: str = Field(
        default=ManagedPipelineWritebackStatus.PENDING_REVIEW.value,
        max_length=32,
    )
    target_kind: str = Field(max_length=32)
    target_id: Optional[uuid.UUID] = Field(default=None, index=True)
    # Optional: a notification/alert node runs standalone (as a root) and
    # sends its configured message with no attached deliverable. Only set when
    # an upstream producer is wired and yields a supported deliverable asset.
    artifact_kind: Optional[str] = Field(default=None, max_length=64)
    artifact_id: Optional[uuid.UUID] = Field(default=None, index=True)
    payload: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    result: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    attempt_count: int = Field(default=0, sa_column_kwargs={"nullable": False})
    last_status_code: Optional[int] = Field(default=None)
    last_error: Optional[str] = Field(default=None, sa_column=Column(Text))
    approved_by: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
    )
    approved_at: Optional[datetime] = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    cancelled_by: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
    )
    cancelled_at: Optional[datetime] = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    sent_at: Optional[datetime] = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
