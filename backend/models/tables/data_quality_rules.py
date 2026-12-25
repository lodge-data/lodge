"""Polymorphic data quality rules attached to any asset.

Each rule is a named check that an evaluator runs on a
schedule. Rules live on ``(asset_kind, asset_id)`` so any kind can
carry rules — today the obvious targets are datatables (column
checks) and documents (chunk-count thresholds), but the model
doesn't assume one consumer.

``rule_type`` picks the evaluator; ``config`` is a JSONB blob whose
shape is producer-owned per type (``column`` + ``min`` + ``max`` for
range, ``column`` + ``pattern`` for regex, etc.). The evaluator
validates the shape at read time — keeping the schema generic means
new rule types land without a migration.

Enabled rules are the only ones the evaluator runs. Soft-disable via
``enabled=False`` so an operator can pause a noisy rule without
losing its history.

Index design:
  - ``(tenant_id, asset_kind, asset_id)`` primary lookup: "show me
    every rule for this asset."
  - ``(tenant_id, enabled)`` secondary: "every rule the evaluator
    should consider on the next tick."

Unique-per-(asset, name) so operators can rename without worrying
about duplicates; the dedup is by convention, not by the same name
existing twice.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import Column
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, Index, SQLModel, UniqueConstraint

from backend.models.base import ProjectBranchMixin, TenantMixin, TimestampMixin, UUIDMixin


class DataQualityRule(
    UUIDMixin,
    TimestampMixin,
    TenantMixin,
    ProjectBranchMixin,
    SQLModel,
    table=True,
):
    """One data quality rule scoped to an asset."""

    __tablename__ = "data_quality_rules"
    __table_args__ = (
        # (asset, name) unique within a tenant so operators can
        # reason about "the row_count rule on this table" by name
        # instead of by UUID.
        UniqueConstraint(
            "tenant_id",
            "asset_kind",
            "asset_id",
            "name",
            "project_branch_id",
            name="uq_dq_rule_asset_name",
            postgresql_nulls_not_distinct=True,
        ),
        Index(
            "ix_dq_rule_asset",
            "tenant_id",
            "asset_kind",
            "asset_id",
        ),
        Index(
            "ix_dq_rule_enabled",
            "tenant_id",
            "enabled",
        ),
        Index("ix_dq_rule_next_scheduled_run", "next_scheduled_run_at"),
        Index("ix_dq_rule_next_retry", "next_retry_at"),
    )

    asset_kind: str = Field(max_length=64)
    asset_id: uuid.UUID = Field()
    # Human-readable rule identifier within the asset scope. Shown in
    # the rule-builder UI and in failure messages.
    name: str = Field(max_length=128)
    # Rule-type name — the evaluator dispatches on this. Kept as a
    # string so new types land without enum migrations; validation at
    # the application layer ensures the evaluator knows what to do.
    rule_type: str = Field(max_length=64)
    # Rule-specific config payload; the evaluator owns the shape.
    config: Optional[dict[str, Any]] = Field(
        default=None,
        sa_column=Column(JSONB, nullable=True),
    )
    description: Optional[str] = Field(default=None, max_length=1024)
    enabled: bool = Field(default=True, index=False)
    required: bool = Field(default=False, index=False)
    created_by: Optional[uuid.UUID] = Field(default=None, foreign_key="users.id", index=True)
    # Optional per-rule cadence. Null means "use the global scheduled
    # quality task cadence"; set by admins when a high-risk asset needs a
    # tighter or looser quality SLA.
    schedule_cron: Optional[str] = Field(default=None, max_length=64)
    last_scheduled_run_at: Optional[datetime] = Field(default=None)
    next_scheduled_run_at: Optional[datetime] = Field(default=None)
    next_retry_at: Optional[datetime] = Field(default=None)
    retry_count: int = Field(default=0)


class DataQualityRuleRead(SQLModel):
    """Response payload for a single rule."""

    model_config = {"from_attributes": True}

    id: uuid.UUID
    asset_kind: str
    asset_id: uuid.UUID
    name: str
    rule_type: str
    config: Optional[dict[str, Any]]
    description: Optional[str]
    enabled: bool
    required: bool
    created_by: Optional[uuid.UUID]
    schedule_cron: Optional[str]
    last_scheduled_run_at: Optional[datetime]
    next_scheduled_run_at: Optional[datetime]
    next_retry_at: Optional[datetime]
    retry_count: int
    created_at: datetime
    updated_at: datetime
