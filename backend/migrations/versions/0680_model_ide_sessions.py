"""Allow governed browser editor sessions to target model source.

Revision ID: 0680
Revises: 0679
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0680"
down_revision = "0679"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "app_ide_sessions",
        sa.Column(
            "model_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("model_assets.id", ondelete="CASCADE"),
            nullable=True,
        ),
    )
    op.create_index("ix_app_ide_sessions_model_id", "app_ide_sessions", ["model_id"])
    op.alter_column("app_ide_sessions", "workspace_id", nullable=True)
    op.create_check_constraint(
        "ck_ide_session_target",
        "app_ide_sessions",
        "(workspace_id IS NOT NULL) <> (model_id IS NOT NULL)",
    )


def downgrade() -> None:
    op.execute("DELETE FROM app_ide_sessions WHERE model_id IS NOT NULL")
    op.drop_constraint("ck_ide_session_target", "app_ide_sessions", type_="check")
    op.alter_column("app_ide_sessions", "workspace_id", nullable=False)
    op.drop_index("ix_app_ide_sessions_model_id", table_name="app_ide_sessions")
    op.drop_column("app_ide_sessions", "model_id")
