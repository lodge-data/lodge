"""Retire the automation activation lifecycle.

Revision ID: 0400
Revises: 0399

``managed_pipeline_definitions.status`` carried a draft -> active lifecycle from
before project branches existed: an automation had to be "activated" before it
could run, and generated Python had to be approved before that. Branches made a
checked-out project branch the isolation boundary, which is what the lifecycle
was standing in for -- work runs on a branch, and merging to Main is the
operator's sign-off. Keeping both meant an operator had to clear a review gate
to run something already isolated from Main.

What survives is the one thing the status column actually decided at runtime:
whether automatic triggers may fire. That becomes an explicit boolean.
Archival keeps using ``archived_at``, which every caller already checks.

The backfill is deliberately conservative: only definitions that were ACTIVE
get ``triggers_enabled = true``. A draft or paused automation's schedules do
not start firing because of this migration.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0400"
down_revision = "0399"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # server_default is required here AND on the model field: writers that
    # bypass the ORM (COPY, raw INSERT) hit a NOT NULL violation otherwise.
    op.add_column(
        "managed_pipeline_definitions",
        sa.Column(
            "triggers_enabled",
            sa.Boolean(),
            nullable=False,
            server_default=sa.true(),
        ),
    )
    op.execute(
        """
        UPDATE managed_pipeline_definitions
        SET triggers_enabled = (status = 'active')
        """
    )
    op.drop_constraint(
        "ck_managed_pipeline_definition_status",
        "managed_pipeline_definitions",
        type_="check",
    )
    op.drop_index(
        "ix_managed_pipeline_definitions_status",
        table_name="managed_pipeline_definitions",
    )
    op.create_index(
        "ix_managed_pipeline_definitions_triggers_enabled",
        "managed_pipeline_definitions",
        ["tenant_id", "triggers_enabled"],
    )
    op.drop_column("managed_pipeline_definitions", "status")


def downgrade() -> None:
    op.add_column(
        "managed_pipeline_definitions",
        sa.Column(
            "status",
            sa.String(length=32),
            nullable=False,
            server_default="draft",
        ),
    )
    # Definitions whose triggers were enabled were the active ones; everything
    # else returns as a draft. The draft/paused distinction is not recoverable
    # because the lifecycle that produced it no longer exists.
    op.execute(
        """
        UPDATE managed_pipeline_definitions
        SET status = CASE
            WHEN archived_at IS NOT NULL THEN 'archived'
            WHEN triggers_enabled THEN 'active'
            ELSE 'draft'
        END
        """
    )
    op.drop_index(
        "ix_managed_pipeline_definitions_triggers_enabled",
        table_name="managed_pipeline_definitions",
    )
    op.create_index(
        "ix_managed_pipeline_definitions_status",
        "managed_pipeline_definitions",
        ["tenant_id", "status"],
    )
    op.create_check_constraint(
        "ck_managed_pipeline_definition_status",
        "managed_pipeline_definitions",
        "status IN ('draft','active','paused','archived')",
    )
    op.drop_column("managed_pipeline_definitions", "triggers_enabled")
