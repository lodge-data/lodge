"""Native TOTP MFA credential row.

One per user with MFA configured. ``confirmed_at IS NULL`` is the
in-flight enrollment state — the user has scanned the QR code but
hasn't yet verified the first 6-digit code, so the login gate
ignores it.

``secret_encrypted`` is Fernet ciphertext of the RFC 4648 base32
secret (uses the same connector key as OIDC client_secret).
``recovery_codes_hashed`` is a JSONB list of bcrypt hashes — the
plaintext recovery codes are emitted to the user exactly once at
setup.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import Column, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import TimestampMixin, UUIDMixin


class MfaCredential(UUIDMixin, TimestampMixin, SQLModel, table=True):
    __tablename__ = "mfa_credentials"
    __table_args__ = (UniqueConstraint("user_id", name="uq_mfa_credentials_user_id"),)

    user_id: uuid.UUID = Field(
        foreign_key="users.id",
        sa_column_kwargs={"nullable": False},
        index=True,
    )
    secret_encrypted: str = Field(max_length=2048, sa_column_kwargs={"nullable": False})
    recovery_codes_hashed: list[str] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False, server_default=text("'[]'::jsonb")),
    )
    confirmed_at: Optional[datetime] = Field(default=None)
    last_used_at: Optional[datetime] = Field(default=None)


class MfaSetupResponse(SQLModel):
    """One-time response surfaced after POST /auth/mfa/setup.

    The plaintext ``secret`` and ``recovery_codes`` are shown to the
    user once and never again; both are bcrypt/Fernet-encrypted at
    rest in the row.
    """

    secret: str
    provisioning_uri: str
    qr_svg_data_url: str = ""
    recovery_codes: list[str]


class MfaStatusResponse(SQLModel):
    """Reported by GET /auth/mfa/status — never includes the secret
    or any recovery code."""

    enrolled: bool
    confirmed: bool
    last_used_at: Optional[datetime] = None
    recovery_codes_remaining: int = 0


__all__ = [
    "MfaCredential",
    "MfaSetupResponse",
    "MfaStatusResponse",
]
