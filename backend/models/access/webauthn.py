"""WebAuthn / passkey credential row.

One row per registered authenticator. A user can register many: a
laptop's platform authenticator, a hardware key, a phone, etc. The
sign-in handshake matches on ``credential_id`` (the FIDO2 binary id
returned by the authenticator) and verifies the assertion against
the stored ``public_key``.

``sign_count`` is the per-credential counter the authenticator
increments on every assertion. The webauthn library raises if the
asserted counter goes backwards (cloned-device detection); the
service helper updates the row to the new value on every successful
verify.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import UniqueConstraint
from sqlmodel import Field, SQLModel

from backend.models.base import TimestampMixin, UUIDMixin


class WebauthnCredential(UUIDMixin, TimestampMixin, SQLModel, table=True):
    __tablename__ = "webauthn_credentials"
    __table_args__ = (
        UniqueConstraint("credential_id", name="uq_webauthn_credentials_credential_id"),
    )

    user_id: uuid.UUID = Field(
        foreign_key="users.id",
        sa_column_kwargs={"nullable": False},
        index=True,
    )
    # Base64url-encoded FIDO2 credential id.
    credential_id: str = Field(max_length=512, sa_column_kwargs={"nullable": False})
    # Base64url-encoded COSE public key bytes.
    public_key: str = Field(sa_column_kwargs={"nullable": False})
    sign_count: int = Field(
        default=0,
        sa_column_kwargs={"nullable": False, "server_default": "0"},
    )
    aaguid: Optional[str] = Field(default=None, max_length=64)
    friendly_name: str = Field(max_length=128, sa_column_kwargs={"nullable": False})
    last_used_at: Optional[datetime] = Field(default=None)


class WebauthnCredentialRead(SQLModel):
    """Listing shape: never includes the public key bytes (operators
    don't need them, and the credential id is enough to identify a
    row for delete)."""

    model_config = {"from_attributes": True}

    id: uuid.UUID
    credential_id: str
    friendly_name: str
    aaguid: Optional[str]
    sign_count: int
    last_used_at: Optional[datetime]
    created_at: datetime
    updated_at: datetime


__all__ = [
    "WebauthnCredential",
    "WebauthnCredentialRead",
]
