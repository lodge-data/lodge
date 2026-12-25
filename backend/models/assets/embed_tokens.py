"""Polymorphic capability tokens for read-only asset embeds.

A token entry binds one (asset_kind, asset_id) reference to one
SHA-256-hashed capability secret, with optional expiry and
view-count caps. The plaintext is generated on issue and never
stored — same threat model as personal API keys: a DB
read of this table cannot recover the token plaintext.

Tenant-scoped isolation. No FK on (asset_kind,
asset_id) because each kind lives in its own table; the
service helper validates the asset exists at issue time.

The unique constraint on ``token_hash`` is global — a hash
collision across the deployment would be a SHA-256 break, but
the unique gate also defends against a buggy CSPRNG by
surfacing duplicates as IntegrityError instead of silently
issuing the same token twice.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import Column, ForeignKey, Index, UniqueConstraint
from sqlmodel import Field, SQLModel

from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin


class AssetEmbedToken(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    """One issued embed-token row."""

    __tablename__ = "asset_embed_tokens"
    __branch_main_only__ = True
    __table_args__ = (
        UniqueConstraint("token_hash", name="uq_asset_embed_tokens_token_hash"),
        Index("ix_asset_embed_tokens_asset", "asset_kind", "asset_id"),
    )

    asset_kind: str = Field(max_length=64, sa_column_kwargs={"nullable": False})
    asset_id: uuid.UUID = Field(sa_column_kwargs={"nullable": False})
    # The project of the embedded publication, recorded at issue. The token's reader
    # is confined to this one project by row-level security.
    project_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=True, index=True),
    )
    # Existing tokens remain frozen-snapshot-only. The interactive mode is an
    # explicit capability whose public routes revalidate policy and scope.
    content_mode: str = Field(
        default="snapshot",
        max_length=32,
        sa_column_kwargs={"nullable": False, "server_default": "snapshot"},
    )
    promotion_label: Optional[str] = Field(default=None, max_length=80)
    promotion_url: Optional[str] = Field(default=None, max_length=2048)
    # SHA-256 hex digest of the plaintext token. 64 chars exactly.
    token_hash: str = Field(max_length=64, sa_column_kwargs={"nullable": False})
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


__all__ = ["AssetEmbedToken"]
