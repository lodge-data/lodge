"""Polymorphic asset health metrics table.

Each row is one (metric_name, value) reading for a specific asset
computed at a point in time. A health worker periodically
writes these rows; the admin health dashboard reads the
latest row per ``(asset_kind, asset_id, metric_name)`` to render
status tiles. Admin bulk ops and orphan detection
also consult the same metrics.

Why a separate table from ``asset_materializations``:
  - materializations are append-only events — one per write. They
    capture "this asset was written now". Health is *derived*: a
    computation over the current state ("this asset has 0 rows",
    "this entity has no source document"). Conflating the two would
    force the dashboard to either scan the full stream or re-compute
    on every view.
  - we want to query "latest value per metric per asset" cheaply;
    that's a straight primary-key-style lookup on this table, not a
    windowed query over an event stream.

Design notes:
  - ``value`` is a generic JSONB blob so a metric can carry whatever
    shape it needs (``{"rows": 12}``, ``{"status": "stale"}``,
    ``{"error_rate": 0.03, "window_hours": 24}``). The writer defines
    the shape per metric name; the reader coerces at display time.
  - ``tenant_id`` leads the primary dedup index so tenant-scoped queries
    stay planner-friendly.
  - Unique on ``(tenant_id, asset_kind, asset_id, metric_name)`` so a
    worker re-computing the same metric upserts rather than appends —
    we keep only the latest reading to avoid unbounded growth.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import Column
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, Index, SQLModel, UniqueConstraint

from backend.models.base import ProjectBranchMixin, TenantMixin, TimestampMixin, UUIDMixin


class AssetHealth(
    UUIDMixin,
    TimestampMixin,
    TenantMixin,
    ProjectBranchMixin,
    SQLModel,
    table=True,
):
    """One latest-value health metric reading for an asset."""

    __tablename__ = "asset_health"
    __table_args__ = (
        # Dedup on (tenant, asset, metric) so re-computing the same
        # metric is an upsert, not an append. Without this the table
        # would grow unbounded and the "latest value" query would
        # need an ORDER BY / LIMIT per read.
        UniqueConstraint(
            "tenant_id",
            "asset_kind",
            "asset_id",
            "metric_name",
            "project_branch_id",
            name="uq_asset_health_asset_metric",
            postgresql_nulls_not_distinct=True,
        ),
        # Dashboard hot path: "every metric for this asset". Leading
        # with tenant so tenant partitioning doesn't require an
        # index rebuild.
        Index(
            "ix_asset_health_asset",
            "tenant_id",
            "asset_kind",
            "asset_id",
        ),
        # Cross-asset summaries: "every asset with metric X".
        Index(
            "ix_asset_health_metric",
            "tenant_id",
            "metric_name",
        ),
    )

    asset_kind: str = Field(max_length=64)
    asset_id: uuid.UUID = Field()
    metric_name: str = Field(max_length=64)
    # Generic JSONB — metric-specific shape is producer-owned. See
    # module docstring for examples.
    value: Optional[dict[str, Any]] = Field(
        default=None,
        sa_column=Column(JSONB, nullable=True),
    )
    computed_at: datetime = Field()


class AssetHealthRead(SQLModel):
    """Response payload for a single metric reading."""

    model_config = {"from_attributes": True}

    id: uuid.UUID
    asset_kind: str
    asset_id: uuid.UUID
    metric_name: str
    value: Optional[dict[str, Any]]
    computed_at: datetime
    created_at: datetime
    updated_at: datetime
