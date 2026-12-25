"""Visible auth-session record.

Mirrors the Redis revocation state with a queryable row so users
can see "where am I logged in" and admins can audit + force-logout
by row id. One row per refresh token issuance; last_seen_at is
updated on every access-token validate, revoked_at is stamped on
logout or admin revoke.

The refresh-token's SHA-256 hash is the join key. We never store
the JWT itself.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import UniqueConstraint
from sqlmodel import Field, SQLModel

from backend.models.base import UUIDMixin, utcnow


class AuthSession(UUIDMixin, SQLModel, table=True):
    __tablename__ = "auth_sessions"
    __table_args__ = (
        UniqueConstraint("refresh_token_hash", name="uq_auth_sessions_refresh_token_hash"),
    )

    user_id: uuid.UUID = Field(
        foreign_key="users.id",
        sa_column_kwargs={"nullable": False},
        index=True,
    )
    refresh_token_hash: str = Field(
        max_length=128,
        sa_column_kwargs={"nullable": False},
    )
    device_label: str = Field(max_length=128, sa_column_kwargs={"nullable": False})
    ip_address: Optional[str] = Field(default=None, max_length=64)
    user_agent: Optional[str] = Field(default=None)
    auth_method: str = Field(max_length=32, sa_column_kwargs={"nullable": False})
    created_at: datetime = Field(default_factory=utcnow, sa_column_kwargs={"nullable": False})
    last_seen_at: datetime = Field(default_factory=utcnow, sa_column_kwargs={"nullable": False})
    revoked_at: Optional[datetime] = Field(default=None)


class AuthSessionRead(SQLModel):
    """Listing shape. Refresh-token hash never echoed back — it's a
    pseudo-secret (allows recognizing the same session across clients)."""

    model_config = {"from_attributes": True}

    id: uuid.UUID
    device_label: str
    ip_address: Optional[str]
    user_agent: Optional[str]
    auth_method: str
    created_at: datetime
    last_seen_at: datetime
    revoked_at: Optional[datetime]
    is_current: bool = False


__all__ = ["AuthSession", "AuthSessionRead"]
