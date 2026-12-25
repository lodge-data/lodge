"""Generic platform usage events.

Append-only metering stream. One row per measurement across
the platform — storage gauges, compute durations, LLM token
consumption, API call counts, active-user samples.

Each metric carries a "kind" semantic (counter vs gauge) that
the read layer applies — see :mod:`backend.modules.metering`
for the canonical list and the helpers that pick the right
aggregation per metric.

Distinct from :class:`backend.models.transforms.usage_events.TransformUsageEvent`
(transform-run-specific cost attribution). The storage / compute /
LLM hooks emit into this stream, and the read layer consumes it
for quotas + dashboards.

``project_id`` and ``user_id`` are nullable + use ON DELETE
SET NULL on the FK so deleted projects and erased users don't
truncate the tenant-level billing record.

GDPR erasure note: SET NULL clears the FK but does NOT scrub
the ``details`` JSONB. Emission sites MUST
NOT put user-identifying values into ``details`` — keep it to
metric-specific attributes (endpoint path, model name, byte
counts). When a row's identifying value is the user_id itself,
clearing the FK is sufficient anonymization for tenant-level
billing roll-ups. If a future emission site genuinely needs to
record a user-identifying detail, it must coordinate with the
erasure tombstone hook to scrub the relevant ``details`` keys
on erasure.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import BigInteger, CheckConstraint, Column, DateTime, ForeignKey, Index
from sqlalchemy import text as sa_text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import TenantMixin, UUIDMixin

# Canonical metric names. Single source for both the model's CHECK
# constraint and the service-layer ``CANONICAL_METRICS`` set — keeps
# the two from drifting silently. The migration carries an identical
# literal string and is frozen by revision id; the test
# ``test_canonical_set_matches_db_check_constraint`` pins the three
# representations together.
USAGE_METRIC_NAMES: tuple[str, ...] = (
    "storage_bytes",
    "database_bytes",
    "compute_ms",
    "llm_tokens_input",
    "llm_tokens_output",
    "api_calls",
    "active_users",
    "external_provider_requests",
)


def _build_metric_check_clause() -> str:
    quoted = ",".join(f"'{name}'" for name in USAGE_METRIC_NAMES)
    return f"metric IN ({quoted})"


class UsageEvent(UUIDMixin, TenantMixin, SQLModel, table=True):
    """One platform-wide usage measurement."""

    __tablename__ = "usage_events"
    __table_args__ = (
        Index(
            "ix_usage_events_tenant_metric_emitted",
            "tenant_id",
            "metric",
            sa_text("emitted_at DESC"),
        ),
        Index(
            "ix_usage_events_tenant_project_metric_emitted",
            "tenant_id",
            "project_id",
            "metric",
            sa_text("emitted_at DESC"),
        ),
        CheckConstraint(
            _build_metric_check_clause(),
            name="ck_usage_events_metric",
        ),
        # Usage is a tenant fact, never a branch's (UNBRANCHED_PLANE_TABLES).
        # The column remains for rows labelled before migration 0614; the
        # constraint is NOT VALID there until relabel_unbranched_rows_to_main
        # validates it.
        CheckConstraint("project_branch_id IS NULL", name="ck_usage_events_unbranched"),
    )

    project_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("projects.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    # Always NULL for new rows (ck_usage_events_unbranched). SET NULL, not
    # CASCADE: deleting a branch must not delete usage labelled before 0614.
    project_branch_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("project_branches.id", ondelete="SET NULL"),
            nullable=True,
            index=True,
        ),
    )
    user_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    metric: str = Field(max_length=64)
    quantity: int = Field(sa_column=Column(BigInteger, nullable=False))
    emitted_at: datetime = Field(
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )
    details: Optional[dict[str, Any]] = Field(
        default=None,
        sa_column=Column(JSONB, nullable=True),
    )


__all__ = ["USAGE_METRIC_NAMES", "UsageEvent"]
