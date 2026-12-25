"""Add direct entity time-series observations.

Revision ID: 0503
Revises: 0502
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0503"
down_revision = "0502"
branch_labels = None
depends_on = None

TABLE = "entity_timeseries_observations"


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("project_branch_id", sa.Uuid(), nullable=True),
        sa.Column("entity_id", sa.Uuid(), nullable=False),
        sa.Column("property_name", sa.String(length=256), nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("valid_from", sa.DateTime(timezone=True), nullable=True),
        sa.Column("valid_to", sa.DateTime(timezone=True), nullable=True),
        sa.Column("value", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("value_type", sa.String(length=16), nullable=False),
        sa.Column("deduplication_key", sa.String(length=64), nullable=False),
        sa.Column("evidence", sa.Text(), nullable=False),
        sa.Column("source_locator", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("actor_id", sa.Uuid(), nullable=True),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["project_branch_id"], ["project_branches.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["entity_id"], ["entities.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["actor_id"], ["users.id"], ondelete="SET NULL"),
        sa.CheckConstraint(
            "value_type IN ('number', 'string', 'boolean', 'datetime')",
            name="ck_entity_ts_observations_value_type",
        ),
        sa.CheckConstraint(
            "valid_from IS NULL OR valid_to IS NULL OR valid_from <= valid_to",
            name="ck_entity_ts_observations_valid_interval",
        ),
        sa.CheckConstraint(
            "valid_to IS NULL OR valid_from IS NOT NULL",
            name="ck_entity_ts_observations_valid_to_requires_from",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_entity_ts_observations_read",
        TABLE,
        ["entity_id", "property_name", "observed_at", "id"],
    )
    op.create_index(
        "uq_entity_ts_observations_dedup",
        TABLE,
        ["entity_id", "property_name", "project_branch_id", "deduplication_key"],
        unique=True,
        postgresql_nulls_not_distinct=True,
    )
    op.create_index("ix_entity_ts_observations_project", TABLE, ["project_id"])
    op.create_index("ix_entity_ts_observations_branch", TABLE, ["project_branch_id"])
    op.create_index("ix_entity_timeseries_observations_tenant_id", TABLE, ["tenant_id"])


def downgrade() -> None:
    op.drop_table(TABLE)
