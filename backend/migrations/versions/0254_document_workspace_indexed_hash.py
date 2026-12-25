"""add document workspace indexed text hash

Revision ID: 0254
Revises: 0253
Create Date: 2026-06-03
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0254"
down_revision = "0253"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "document_workspaces",
        sa.Column("materialized_text_indexed_hash", sa.String(length=64), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("document_workspaces", "materialized_text_indexed_hash")
