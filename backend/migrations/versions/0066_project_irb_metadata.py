"""add irb_metadata column to projects

Revision ID: 0066
Revises: 0065
Create Date: 2026-04-19 10:45:00.000000

IRB / ethics metadata per project — protocol number, approval
window, PI, consent basis. Research deployments gating asset
access on protocol expiry read from this column.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0066"
down_revision: Union[str, None] = "0065"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_column(table: str, column: str) -> bool:
    cols = {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}
    return column in cols


def upgrade() -> None:
    if _has_column("projects", "irb_metadata"):
        return
    op.add_column(
        "projects",
        sa.Column("irb_metadata", JSONB, nullable=True),
    )


def downgrade() -> None:
    # Symmetric idempotence with ``upgrade`` — matches the 0065
    # pattern so partial-deploy rollbacks don't crash.
    if _has_column("projects", "irb_metadata"):
        op.drop_column("projects", "irb_metadata")
