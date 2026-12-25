"""Add optional project scope to broadcast messages.

Revision ID: 0283
Revises: 0282
Create Date: 2026-06-07
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0283"
down_revision = "0282"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "broadcast_messages",
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.create_foreign_key(
        "fk_broadcast_messages_project_id_projects",
        "broadcast_messages",
        "projects",
        ["project_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_index(
        "ix_broadcast_messages_project_id",
        "broadcast_messages",
        ["project_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_broadcast_messages_project_id", table_name="broadcast_messages")
    op.drop_constraint(
        "fk_broadcast_messages_project_id_projects",
        "broadcast_messages",
        type_="foreignkey",
    )
    op.drop_column("broadcast_messages", "project_id")
