"""Polymorphic capability tokens for sharing one asset with an
external collaborator.

Same threat-model shape as :mod:`backend.models.assets.embed_tokens`
— plaintext-once, SHA-256 hash storage, optional
expires_at + max_views + revoked_at — but adds a bcrypt-hashed
password column for defence-in-depth on shareable assets that
target a single recipient (vs embeds, which are intentionally
public-once-the-token-is-out).

Tenant-scoped isolation. Polymorphic
``(asset_kind, asset_id)`` reference; no FK because each kind
lives in a different table — the service helper validates the
asset exists at issue time.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import Column, ForeignKey, Index, UniqueConstraint
from sqlmodel import Field, SQLModel

from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin


class AssetShareLink(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    """One issued share-link row."""

    __tablename__ = "asset_share_links"
    __branch_main_only__ = True
    __table_args__ = (
        UniqueConstraint("token_hash", name="uq_asset_share_links_token_hash"),
        Index("ix_asset_share_links_asset", "asset_kind", "asset_id"),
    )

    asset_kind: str = Field(max_length=64, sa_column_kwargs={"nullable": False})
    asset_id: uuid.UUID = Field(sa_column_kwargs={"nullable": False})
    # SHA-256 hex digest of the plaintext share token.
    token_hash: str = Field(max_length=64, sa_column_kwargs={"nullable": False})
    # bcrypt hash of the optional password. NULL means no
    # password gate — token alone grants access. 128 chars
    # covers bcrypt's max output length comfortably.
    password_hash: Optional[str] = Field(default=None, max_length=128)
    expires_at: Optional[datetime] = Field(default=None)
    max_views: Optional[int] = Field(default=None, ge=0)
    view_count: int = Field(default=0, ge=0)
    revoked_at: Optional[datetime] = Field(default=None)
    created_by: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )


__all__ = ["AssetShareLink"]
