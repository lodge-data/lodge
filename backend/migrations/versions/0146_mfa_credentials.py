"""Native TOTP MFA credentials for local-auth users (K05).

One row per user with MFA configured. ``confirmed_at IS NULL`` means
the user has started enrollment (scanned the QR code) but hasn't yet
verified the first 6-digit code; the login gate ignores those rows.

The ``secret_encrypted`` column stores the Fernet ciphertext of the
RFC 4648 base32 secret. ``recovery_codes_hashed`` is a JSONB array of
bcrypt-hashed recovery codes (10 codes per enrollment); the plaintext
is shown to the user exactly once during setup. ``last_used_at``
tracks the most recent successful TOTP verification so an admin
auditing a compromised account can see the last legitimate sign-in.

Revision ID: 0146
Revises: 0145
Create Date: 2026-05-01 22:55:00.000000
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0146"
down_revision: Union[str, None] = "0145"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "mfa_credentials",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "secret_encrypted",
            sa.String(length=2048),
            nullable=False,
        ),
        sa.Column(
            "recovery_codes_hashed",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column(
            "confirmed_at",
            sa.DateTime(timezone=True),
            nullable=True,
        ),
        sa.Column(
            "last_used_at",
            sa.DateTime(timezone=True),
            nullable=True,
        ),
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
        sa.UniqueConstraint("user_id", name="uq_mfa_credentials_user_id"),
    )
    op.create_index(
        "ix_mfa_credentials_user_id",
        "mfa_credentials",
        ["user_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_mfa_credentials_user_id", table_name="mfa_credentials")
    op.drop_table("mfa_credentials")
