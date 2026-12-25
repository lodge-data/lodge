"""add embedding dimensions to llm models

Revision ID: 0217
Revises: 0216
Create Date: 2026-05-22 16:45:00.000000
"""

import sqlalchemy as sa
from alembic import op

revision = "0217"
down_revision = "0216"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "llm_models",
        sa.Column("embedding_dimensions", sa.Integer(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("llm_models", "embedding_dimensions")
