"""Add required flag to data quality rules

Revision ID: 0135
Revises: 0134
Create Date: 2026-04-30
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0135"
down_revision = "0134"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "data_quality_rules",
        sa.Column("required", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.alter_column("data_quality_rules", "required", server_default=None)


def downgrade() -> None:
    op.drop_column("data_quality_rules", "required")
