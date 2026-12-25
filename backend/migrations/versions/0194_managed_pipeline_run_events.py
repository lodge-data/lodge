"""managed pipeline run events

Revision ID: 0194
Revises: 0193
Create Date: 2026-05-16 16:00:00.000000

New append-only audit trail of managed-pipeline run state transitions.
The streaming Pipelines UX renders an activity log per run; live tabs
derive that log from snapshot diffs, but a cold page load on a
historic run needs persistence to show the timeline. The table is not
a queue -- nothing reads it to make decisions; ``advance_pipeline_run``
keeps writing the source-of-truth status onto ``managed_pipeline_runs``
and ``_run_nodes`` as before.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0194"
down_revision: Union[str, None] = "0193"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "managed_pipeline_run_events",
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("node_key", sa.String(length=128), nullable=True),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column(
            "payload",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "emitted_at",
            sa.DateTime(timezone=True),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["run_id"], ["managed_pipeline_runs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_managed_pipeline_run_events_project_id",
        "managed_pipeline_run_events",
        ["project_id"],
    )
    op.create_index(
        "ix_managed_pipeline_run_events_emitted_at",
        "managed_pipeline_run_events",
        ["emitted_at"],
    )
    op.create_index(
        "ix_managed_pipeline_run_events_run_emitted",
        "managed_pipeline_run_events",
        ["run_id", "emitted_at"],
    )
    op.create_index(
        "ix_managed_pipeline_run_events_tenant_run",
        "managed_pipeline_run_events",
        ["tenant_id", "run_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_managed_pipeline_run_events_tenant_run",
        table_name="managed_pipeline_run_events",
    )
    op.drop_index(
        "ix_managed_pipeline_run_events_run_emitted",
        table_name="managed_pipeline_run_events",
    )
    op.drop_index(
        "ix_managed_pipeline_run_events_emitted_at",
        table_name="managed_pipeline_run_events",
    )
    op.drop_index(
        "ix_managed_pipeline_run_events_project_id",
        table_name="managed_pipeline_run_events",
    )
    op.drop_table("managed_pipeline_run_events")
