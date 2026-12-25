"""Require operator acceptance before provisioning a free workspace.

Revision ID: 0486
Revises: 0485
Create Date: 2026-08-26 00:00:00.000000
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0486"
down_revision: Union[str, None] = "0485"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "self_serve_signups",
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "self_serve_signups",
        sa.Column("accepted_by_user_id", sa.Uuid(), nullable=True),
    )
    op.add_column(
        "self_serve_signups",
        sa.Column("accepted_by_email", sa.String(length=320), nullable=True),
    )
    op.create_index(
        "ix_self_serve_signups_accepted_at",
        "self_serve_signups",
        ["accepted_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_self_serve_signups_accepted_at", table_name="self_serve_signups")
    op.drop_column("self_serve_signups", "accepted_by_email")
    op.drop_column("self_serve_signups", "accepted_by_user_id")
    op.drop_column("self_serve_signups", "accepted_at")
