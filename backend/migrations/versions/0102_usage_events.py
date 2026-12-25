"""usage_events

Revision ID: 0102
Revises: 0101
Create Date: 2026-04-27 17:30:00.000000

Generic cross-cutting metering stream. One row per measurement
across the platform: storage gauges, compute durations, LLM
token consumption, API call counts, active-user samples.

Distinct from ``transform_usage_events`` — that table
is transform-runtime-specific (kind, outcome, output_bytes,
runner_exit_code). This is the platform-wide metric stream that
metered hooks, quotas, dashboards, admin reports, and cost attribution
read from.

Append-only. Retention is delegated to the generic policy
sweep — operators can configure per-metric windows once a
dedicated retention rule lands; until then rows accumulate and
admins can purge manually.

CHECK constraint pins the canonical metric set. Adding a new
metric requires a dedicated migration — deliberate friction so
ad-hoc strings cannot enter the stream and break aggregations.
The literal here is byte-identical to ``USAGE_METRIC_NAMES`` in
``backend/models/usage_event.py``; the test
``test_canonical_set_matches_db_check_constraint`` pins the two
together and fires immediately if either drifts.

``project_id`` and ``user_id`` use ``ON DELETE SET NULL`` so
deleted projects / erased users don't take
their billing history with them — the row stays, the FK clears,
and tenant-level rollups remain accurate.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0102"
down_revision: Union[str, None] = "0101"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_table(name: str) -> bool:
    return sa.inspect(op.get_bind()).has_table(name)


def upgrade() -> None:
    if _has_table("usage_events"):
        return
    op.create_table(
        "usage_events",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column(
            "project_id",
            sa.Uuid(),
            sa.ForeignKey("projects.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "user_id",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("metric", sa.String(length=64), nullable=False),
        sa.Column("quantity", sa.BigInteger(), nullable=False),
        sa.Column("emitted_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "details",
            sa.dialects.postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
        sa.CheckConstraint(
            "metric IN ("
            "'storage_bytes',"
            "'compute_ms',"
            "'llm_tokens_input',"
            "'llm_tokens_output',"
            "'api_calls',"
            "'active_users'"
            ")",
            name="ck_usage_events_metric",
        ),
    )
    # Tenant rollup (every aggregation for billing UIs runs through this).
    op.create_index(
        "ix_usage_events_tenant_metric_emitted",
        "usage_events",
        ["tenant_id", "metric", sa.text("emitted_at DESC")],
    )
    # Per-project rollup. Composite carries metric so a single
    # index handles both "project usage by metric" and the
    # latest-row gauge lookup pattern.
    op.create_index(
        "ix_usage_events_tenant_project_metric_emitted",
        "usage_events",
        [
            "tenant_id",
            "project_id",
            "metric",
            sa.text("emitted_at DESC"),
        ],
    )


def downgrade() -> None:
    op.drop_index("ix_usage_events_tenant_project_metric_emitted", table_name="usage_events")
    op.drop_index("ix_usage_events_tenant_metric_emitted", table_name="usage_events")
    op.drop_table("usage_events")
