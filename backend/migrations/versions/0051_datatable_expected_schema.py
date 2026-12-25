"""add expected_schema column to data_tables

Revision ID: 0051
Revises: 0050
Create Date: 2026-04-18 20:50:00.000000

Nullable JSONB column holding the operator-pinned canonical column
list. NULL (default) = no expectations declared.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0051"
down_revision: Union[str, None] = "0050"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_column(table: str, column: str) -> bool:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if not insp.has_table(table):
        return False
    return column in {c["name"] for c in insp.get_columns(table)}


def upgrade() -> None:
    if _has_column("data_tables", "expected_schema"):
        return
    op.add_column(
        "data_tables",
        sa.Column("expected_schema", JSONB(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("data_tables", "expected_schema")
