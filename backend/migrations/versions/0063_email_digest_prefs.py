"""create email_digest_prefs table

Revision ID: 0063
Revises: 0062
Create Date: 2026-04-19 00:50:00.000000

Per-user email digest cadence. See
``backend/models/email_digest_pref.py`` for rationale.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0063"
down_revision: Union[str, None] = "0062"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_table(name: str) -> bool:
    return sa.inspect(op.get_bind()).has_table(name)


def upgrade() -> None:
    if _has_table("email_digest_prefs"):
        return
    op.create_table(
        "email_digest_prefs",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column(
            "user_id",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("cadence", sa.String(length=16), nullable=False),
        sa.Column("test_mode", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("last_sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "cadence IN ('daily', 'weekly', 'off')",
            name="ck_email_digest_pref_cadence",
        ),
    )
    op.create_unique_constraint(
        "uq_email_digest_pref_user",
        "email_digest_prefs",
        ["user_id"],
    )
    op.create_index(
        "ix_email_digest_pref_last_sent_at",
        "email_digest_prefs",
        ["last_sent_at"],
    )
    op.create_index(
        "ix_email_digest_pref_tenant_id",
        "email_digest_prefs",
        ["tenant_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_email_digest_pref_tenant_id", table_name="email_digest_prefs")
    op.drop_index("ix_email_digest_pref_last_sent_at", table_name="email_digest_prefs")
    op.drop_constraint(
        "uq_email_digest_pref_user",
        "email_digest_prefs",
        type_="unique",
    )
    op.drop_table("email_digest_prefs")
