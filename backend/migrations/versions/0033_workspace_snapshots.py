"""add workspace_snapshots table

Revision ID: 0033
Revises: 0032
Create Date: 2026-04-17 23:00:00.000000

Per-workspace arrow history. Replaces the old per-message
``workspace_state`` blob as the cross-chat source of truth: any chat
that opens workspace X steps through the same snapshot sequence.
Polymorphic via ``workspace_kind`` + ``workspace_id``; append-only at
the API layer.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0033"
down_revision: Union[str, None] = "0032"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "workspace_snapshots",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("workspace_kind", sa.String(length=32), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column(
            "state",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column(
            "conversation_id",
            sa.Uuid(),
            sa.ForeignKey("conversations.id"),
            nullable=True,
        ),
        sa.Column(
            "message_id",
            sa.Uuid(),
            sa.ForeignKey("messages.id"),
            nullable=True,
        ),
        sa.Column(
            "created_by",
            sa.Uuid(),
            sa.ForeignKey("users.id"),
            nullable=True,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )
    op.create_index(
        "ix_workspace_snapshots_workspace_id",
        "workspace_snapshots",
        ["workspace_id"],
    )
    op.create_index(
        "ix_workspace_snapshots_conversation_id",
        "workspace_snapshots",
        ["conversation_id"],
    )
    op.create_index(
        "ix_workspace_snapshots_message_id",
        "workspace_snapshots",
        ["message_id"],
    )
    op.create_index(
        "ix_workspace_snapshots_created_by",
        "workspace_snapshots",
        ["created_by"],
    )
    # Composite index for the primary query pattern: "load the most
    # recent N snapshots for (kind, id)".
    op.create_index(
        "ix_workspace_snapshots_kind_id_created",
        "workspace_snapshots",
        ["workspace_kind", "workspace_id", "created_at"],
    )
    op.create_check_constraint(
        "ck_workspace_snapshots_kind",
        "workspace_snapshots",
        "workspace_kind IN ('network', 'qualitative', 'notebook', 'publication')",
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_workspace_snapshots_kind",
        "workspace_snapshots",
        type_="check",
    )
    op.drop_index(
        "ix_workspace_snapshots_kind_id_created",
        table_name="workspace_snapshots",
    )
    op.drop_index(
        "ix_workspace_snapshots_created_by",
        table_name="workspace_snapshots",
    )
    op.drop_index(
        "ix_workspace_snapshots_message_id",
        table_name="workspace_snapshots",
    )
    op.drop_index(
        "ix_workspace_snapshots_conversation_id",
        table_name="workspace_snapshots",
    )
    op.drop_index(
        "ix_workspace_snapshots_workspace_id",
        table_name="workspace_snapshots",
    )
    op.drop_table("workspace_snapshots")
