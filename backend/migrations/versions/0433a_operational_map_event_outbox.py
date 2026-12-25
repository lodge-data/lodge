"""Commit-ordered operational map event outbox.

Revision ID: 0433a
Revises: 0433

Renumbered from ``0433``: two concurrently merged branches each added a
migration numbered ``0433``, leaving the chain with two heads. This is the one
that moved, because databases upgraded between those merges already applied
``0433`` as ``0433_llm_model_reasoning_capability``; renumbering that one
instead would claim ``operational_map_events`` already exists where it does
not, and ``0438`` (which alters that table) would fail.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0433a"
down_revision = "0433"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "operational_map_events",
        sa.Column("sequence", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("domain_event_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("project_branch_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "topics",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column(
            "recorded_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["domain_event_id"],
            ["domain_events.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["project_branch_id"],
            ["project_branches.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("sequence"),
        sa.UniqueConstraint("domain_event_id"),
    )
    op.create_index(
        "ix_operational_map_events_project_id",
        "operational_map_events",
        ["project_id"],
    )
    op.create_index(
        "ix_operational_map_events_project_branch_id",
        "operational_map_events",
        ["project_branch_id"],
    )
    op.create_index(
        "ix_operational_map_events_tenant_id",
        "operational_map_events",
        ["tenant_id"],
    )
    op.create_index(
        "ix_operational_map_events_scope_sequence",
        "operational_map_events",
        ["project_id", "project_branch_id", "sequence"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_operational_map_events_scope_sequence",
        table_name="operational_map_events",
    )
    op.drop_index(
        "ix_operational_map_events_tenant_id",
        table_name="operational_map_events",
    )
    op.drop_index(
        "ix_operational_map_events_project_branch_id",
        table_name="operational_map_events",
    )
    op.drop_index(
        "ix_operational_map_events_project_id",
        table_name="operational_map_events",
    )
    op.drop_table("operational_map_events")
