"""Short-lived credentials for organization members opening a hosted app.

An app published with ``organization`` access is opened by members of the
app's own tenant who are signed in to Lodge. The hosted page cannot send the
Lodge session to the public routes (no public route reads a Lodge credential),
so it exchanges that session, through a signed-in route on the same host, for
one of these credentials. Each is random, stored only as its SHA-256 digest,
valid for one app, one member and the one host it was issued on, and expires
within minutes; the page exchanges again while the Lodge session lives.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import Column, DateTime, ForeignKey, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlmodel import Field, SQLModel

from backend.models.base import TimestampMixin, UUIDMixin


class PublicAppViewerSession(UUIDMixin, TimestampMixin, SQLModel, table=True):
    __tablename__ = "public_app_viewer_sessions"
    __branch_main_only__ = True
    __table_args__ = (
        UniqueConstraint("token_hash", name="uq_public_app_viewer_sessions_token_hash"),
    )

    #: The app's tenant, which is also the member's: never NULL.
    tenant_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    )
    #: No foreign key: one would take ``FOR KEY SHARE`` on the app's row, and
    #: publishing, IDE saves and history captures hold ``FOR UPDATE`` there for
    #: seconds. Every use checks the app the live publication resolves to, and
    #: deleting the app deletes its credentials by trigger (migration 0905).
    app_workspace_id: uuid.UUID = Field(
        sa_column=Column(PG_UUID(as_uuid=True), nullable=False, index=True)
    )
    user_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    )
    token_hash: str = Field(sa_column=Column(Text, nullable=False))
    #: The lowercased host (with any port) the credential was issued on.
    host: str = Field(sa_column=Column(Text, nullable=False))
    expires_at: datetime = Field(sa_column=Column(DateTime(timezone=True), nullable=False))
    revoked_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True)
    )


__all__ = ["PublicAppViewerSession"]
