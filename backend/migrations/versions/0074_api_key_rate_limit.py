"""add rate_limit_per_minute to api_keys

Revision ID: 0074
Revises: 0073
Create Date: 2026-04-19 23:30:00.000000

Nullable int column so existing keys inherit "no per-key limit"
(the default) and only operators who explicitly set a limit on
POST /api/api-keys or via PATCH get enforcement. Enforcement
lives in the auth path — see
``backend/modules/api_keys/rate_limit.py``.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0074"
down_revision: Union[str, None] = "0073"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_column(table: str, column: str) -> bool:
    inspector = sa.inspect(op.get_bind())
    cols = [c["name"] for c in inspector.get_columns(table)]
    return column in cols


def upgrade() -> None:
    if not _has_column("api_keys", "rate_limit_per_minute"):
        op.add_column(
            "api_keys",
            sa.Column("rate_limit_per_minute", sa.Integer(), nullable=True),
        )


def downgrade() -> None:
    if _has_column("api_keys", "rate_limit_per_minute"):
        op.drop_column("api_keys", "rate_limit_per_minute")
