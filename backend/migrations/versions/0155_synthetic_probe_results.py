"""Synthetic probe result tracking (M02).

One row per probe-tick attempt. The probe runner inserts a new
row each time a probe fires (success or failure) so an operator
can see the time-series shape of probe outcomes per critical
path.

The L10 alert dispatcher consumes the most recent failure rows
to decide whether to page on-call. This table is durable
evidence + chart source.

Revision ID: 0155
Revises: 0154
Create Date: 2026-05-02 12:55:00.000000
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0155"
down_revision: Union[str, None] = "0154"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "synthetic_probe_results",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("probe_name", sa.String(length=64), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("duration_ms", sa.Integer, nullable=False),
        sa.Column("error_text", sa.Text, nullable=True),
        sa.CheckConstraint(
            "status IN ('ok', 'failed')",
            name="synthetic_probe_results_status_check",
        ),
    )
    # Newest-first per probe is the dashboard query shape; cover
    # it with a composite index that doesn't blow up the
    # write-path either (probes fire every 5 min by default).
    op.create_index(
        "ix_synthetic_probe_results_probe_started",
        "synthetic_probe_results",
        ["probe_name", sa.text("started_at DESC")],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_synthetic_probe_results_probe_started",
        table_name="synthetic_probe_results",
    )
    op.drop_table("synthetic_probe_results")
