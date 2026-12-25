"""WebAuthn / passkey credentials per user (K06).

A user can register multiple authenticators — TouchID/FaceID on each
laptop, a hardware key, an Android phone — and any one of them
satisfies the second factor at sign-in. Distinct from K05's
``mfa_credentials`` (TOTP, single row per user); a user can mix
TOTP + passkeys, or use either alone.

The ``credential_id`` is the FIDO2 binary identifier; we store it
as base64url text so the auth handshake can match incoming
authenticator responses without re-encoding. ``public_key`` is the
COSE-encoded public key bytes (also stored as base64url for
portability across SQL drivers). ``sign_count`` is updated on every
verified assertion to detect cloned-device attacks.

Revision ID: 0147
Revises: 0146
Create Date: 2026-05-01 23:30:00.000000
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0147"
down_revision: Union[str, None] = "0146"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "webauthn_credentials",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        # Base64url-encoded credential id and public key bytes.
        sa.Column("credential_id", sa.String(length=512), nullable=False),
        sa.Column("public_key", sa.Text(), nullable=False),
        sa.Column(
            "sign_count",
            sa.BigInteger(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        # Authenticator AAGUID is 16 bytes / 36-char UUID; nullable for
        # platform authenticators that omit it.
        sa.Column("aaguid", sa.String(length=64), nullable=True),
        # User-supplied label so the credentials list is recognizable
        # ("MacBook TouchID", "YubiKey 5C", etc.).
        sa.Column("friendly_name", sa.String(length=128), nullable=False),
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
        # credential_id must be unique globally, since the WebAuthn
        # assertion handshake looks up the credential by id alone
        # (the user_id is the answer, not the lookup key).
        sa.UniqueConstraint("credential_id", name="uq_webauthn_credentials_credential_id"),
    )
    op.create_index(
        "ix_webauthn_credentials_user_id",
        "webauthn_credentials",
        ["user_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_webauthn_credentials_user_id", table_name="webauthn_credentials")
    op.drop_table("webauthn_credentials")
