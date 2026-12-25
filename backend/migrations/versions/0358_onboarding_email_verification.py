"""Email-verified stamp on users + delivery channel on setup tokens.

Clicking a password-setup link that was delivered by email proves
mailbox ownership, so consumption of an email-delivered token stamps
``users.email_verified_at``. ``delivered_via_email`` records the
channel at send time (clipboard-copied links prove nothing).

Revision ID: 0358
Revises: 0357
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0358"
down_revision = "0357"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column("email_verified_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "password_setup_tokens",
        sa.Column(
            "delivered_via_email",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("password_setup_tokens", "delivered_via_email")
    op.drop_column("users", "email_verified_at")
