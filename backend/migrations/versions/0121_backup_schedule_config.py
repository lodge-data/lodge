"""backup_schedule_config table

Revision ID: 0121
Revises: 0120
Create Date: 2026-04-28 00:00:00.000000

Single-row runtime config for the scheduled pg_dump task.
Operators set cron, retention_count, and enabled via the admin UI
without restarting the container.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0121"
down_revision = "0120"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "backup_schedule_config",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default="true"),
        sa.Column("cron", sa.String(64), nullable=False, server_default="0 3 * * *"),
        sa.Column("retention_count", sa.Integer(), nullable=False, server_default="7"),
        sa.Column("updated_by", sa.Uuid(), nullable=True),
        sa.ForeignKeyConstraint(["updated_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )


def downgrade() -> None:
    op.drop_table("backup_schedule_config")
