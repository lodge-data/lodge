"""Add transaction delta object key.

Revision ID: 0328
Revises: 0327
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0328"
down_revision: Union[str, None] = "0327"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "data_table_transactions",
        sa.Column("delta_object_key", sa.String(length=512), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("data_table_transactions", "delta_object_key")
