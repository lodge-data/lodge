"""Append-only history of data quality rule evaluations.

Each row = one (rule, asset, ran_at) attempt. The evaluator
writes on every check. The dashboard reads the latest row
per rule for status tiles; the per-asset data-quality tab reads every
row for history.

Why append-only instead of upsert (matching ``asset_health``'s
latest-only pattern): quality is historical evidence — "it's been
failing for 3 days" is a material signal. ``asset_health`` is for
cheap-recompute telemetry where only the latest matters; quality
runs are expensive to repeat and the history is the product.

Key fields:
  - ``rule_id`` — FK to data_quality_rules; nullable with ON DELETE
    SET NULL so post-delete forensics still read the denormalized
    context (rule_type, asset_kind/id, name_at_run) on every row.
  - ``outcome`` — ``pass`` / ``fail`` / ``error``. ``error`` is
    distinct from ``fail`` so infra issues (can't connect, bad SQL)
    don't get mistaken for a rule violation.
  - ``metric`` — generic JSONB with the per-type shape the evaluator
    owns (``{"nulls": 12, "rows": 1000}`` for not_null, etc.).
  - ``message`` — short human-readable summary the dashboard
    surfaces inline.

Index design: ``(rule_id, ran_at DESC)`` for "latest per rule" and
``(tenant_id, outcome, ran_at DESC)`` for dashboard aggregates like
"most recent failures across the tenant".
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import Column, ForeignKey
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, Index, SQLModel

from backend.models.base import ProjectBranchMixin, TenantMixin, TimestampMixin, UUIDMixin


class QualityRun(
    UUIDMixin,
    TimestampMixin,
    TenantMixin,
    ProjectBranchMixin,
    SQLModel,
    table=True,
):
    """One evaluator attempt against one rule."""

    __tablename__ = "quality_runs"
    __table_args__ = (
        # Latest-per-rule hot path.
        Index(
            "ix_quality_run_rule_time",
            "rule_id",
            "ran_at",
        ),
        # Tenant-scoped dashboard aggregate: "most recent failures".
        Index(
            "ix_quality_run_tenant_outcome_time",
            "tenant_id",
            "outcome",
            "ran_at",
        ),
        # Per-asset history view (per-asset data-quality tab).
        Index(
            "ix_quality_run_asset_time",
            "tenant_id",
            "asset_kind",
            "asset_id",
            "ran_at",
        ),
    )

    # Nullable FK so rule deletion doesn't cascade the history away —
    # operators need the evidence trail even after a rule is removed.
    rule_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("data_quality_rules.id", ondelete="SET NULL"),
            nullable=True,
            index=False,
        ),
    )
    # Denormalized snapshot of the rule at evaluation time so rows
    # stay readable after the rule row mutates or disappears.
    rule_name: str = Field(max_length=128)
    rule_type: str = Field(max_length=64)
    asset_kind: str = Field(max_length=64)
    asset_id: uuid.UUID = Field()
    # "pass" / "fail" / "error" — the evaluator is the source of truth.
    outcome: str = Field(max_length=16)
    metric: Optional[dict[str, Any]] = Field(
        default=None,
        sa_column=Column(JSONB, nullable=True),
    )
    message: Optional[str] = Field(default=None, max_length=1024)
    ran_at: datetime = Field()


class QualityRunRead(SQLModel):
    """Response payload for a single run."""

    model_config = {"from_attributes": True}

    id: uuid.UUID
    rule_id: Optional[uuid.UUID]
    rule_name: str
    rule_type: str
    asset_kind: str
    asset_id: uuid.UUID
    outcome: str
    metric: Optional[dict[str, Any]]
    message: Optional[str]
    ran_at: datetime
    created_at: datetime
    updated_at: datetime
