"""Transform usage events.

Append-only per-run cost-attribution metering. Every successful
or failed transform run emits exactly one row carrying the
duration measurement, outcome, output sizing, and (for sandboxed
executors) the subprocess exit code.

Two read paths are indexed:

- ``(transform_id, emitted_at DESC)`` — newest-first timeline
  per transform, drives the per-transform Usage tab in the UI.
- ``(project_id, emitted_at DESC)`` — per-project rollup, drives
  the admin cost-attribution endpoint.

What's intentionally NOT modeled here:

- Per-row retention. The generic retention-policies mechanism
  handles asset retention; these events get swept by the same
  mechanism when the retention scope is extended to per-asset-kind
  tables.
- Live aggregates. Every read query aggregates from raw rows
  (one count + one sum). At expected volumes (a few thousand
  rows per project per month) this is cheap; if a deployment
  generates millions of events we'd add a materialized rollup
  table later.
- Per-cell cost. A "cost" here is wall-clock duration; mapping
  duration to dollars is a follow-on once compute pricing is
  per-deployment configurable.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import BigInteger, CheckConstraint, Column, DateTime, ForeignKey, Index
from sqlalchemy import text as sa_text
from sqlmodel import Field, SQLModel

from backend.models.base import ProjectBranchMixin, TenantMixin, UUIDMixin


class TransformUsageEvent(
    UUIDMixin, TenantMixin, ProjectBranchMixin, SQLModel, table=True
):
    """One run of a transform — observed cost + outcome."""

    __tablename__ = "transform_usage_events"
    __table_args__ = (
        # Per-transform timeline read (newest-first). The DESC
        # text matches the migration so SQLModel.metadata
        # .create_all (used in tests) builds an identically
        # sortable index.
        Index(
            "ix_transform_usage_transform_emitted",
            "transform_id",
            sa_text("emitted_at DESC"),
        ),
        Index(
            "ix_transform_usage_project_emitted",
            "project_id",
            sa_text("emitted_at DESC"),
        ),
        Index(
            "ix_transform_usage_tenant",
            "tenant_id",
        ),
        CheckConstraint(
            "outcome IN ('success', 'error')",
            name="ck_transform_usage_outcome",
        ),
        CheckConstraint(
            "kind IN ('sql', 'python', 'notebook', 'managed')",
            name="ck_transform_usage_kind",
        ),
        CheckConstraint(
            "duration_ms >= 0",
            name="ck_transform_usage_duration_nonneg",
        ),
    )

    transform_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("transforms.id", ondelete="CASCADE"),
            nullable=False,
        ),
    )
    project_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
    )
    kind: str = Field(max_length=32)
    outcome: str = Field(max_length=16)
    duration_ms: int = Field(sa_column=Column(nullable=False, type_=BigInteger))
    output_row_count: Optional[int] = Field(default=None)
    # ``BigInteger`` because parquet outputs from a memory-rich
    # transform can exceed Int32. Real-world transform outputs
    # cap at ~128 MiB via the executor's RLIMIT_FSIZE, well within
    # int4, but the column is BigInt for forward-compat with
    # any future executor that lifts that cap.
    output_bytes: Optional[int] = Field(
        default=None,
        sa_column=Column(BigInteger, nullable=True),
    )
    runner_exit_code: Optional[int] = Field(default=None)
    emitted_at: datetime = Field(
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )
    created_by: Optional[uuid.UUID] = Field(default=None)


__all__ = ["TransformUsageEvent"]
