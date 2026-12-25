"""Per-user Resend and Gmail sending credentials.

Revision ID: 0388
Revises: 0387
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0388"
down_revision = "0387"
branch_labels = None
depends_on = None

_TABLE = "user_email_identities"


def upgrade() -> None:
    op.add_column(_TABLE, sa.Column("provider", sa.String(length=16), nullable=True))
    op.add_column(_TABLE, sa.Column("gmail_address", sa.String(length=320), nullable=True))
    op.add_column(_TABLE, sa.Column("credentials_encrypted", sa.Text(), nullable=True))
    op.add_column(
        _TABLE,
        sa.Column("resend_api_key_updated_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        _TABLE,
        sa.Column("gmail_app_password_updated_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_check_constraint(
        "ck_user_email_identities_provider",
        _TABLE,
        "provider IS NULL OR provider IN ('resend', 'gmail')",
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_user_email_identities_provider",
        _TABLE,
        type_="check",
    )
    op.drop_column(_TABLE, "gmail_app_password_updated_at")
    op.drop_column(_TABLE, "resend_api_key_updated_at")
    op.drop_column(_TABLE, "credentials_encrypted")
    op.drop_column(_TABLE, "gmail_address")
    op.drop_column(_TABLE, "provider")
