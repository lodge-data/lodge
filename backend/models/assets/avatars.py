"""Per-asset images.

An avatar is an optional picture standing in for one specific asset -- this
school's crest, this coach's headshot, this dataset's cover -- as opposed to
the kind mark, which says only what *sort* of thing an asset is. A surface
shows one or the other, never both: the kind is already stated in text
everywhere an avatar appears.

Polymorphic by ``(asset_kind, asset_id)`` rather than a column on each of the
twenty-odd asset tables, following :class:`ProjectAssetPin`. The bytes live in
object storage; this row records where and what.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import Column, ForeignKey
from sqlmodel import Field, SQLModel, UniqueConstraint

from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin

#: How an avatar came to be set. Recorded because the three have different
#: authority: a person's upload outranks an agent's assignment, and both
#: outrank a value read off an ontology property.
AVATAR_SOURCE_UPLOAD = "upload"
AVATAR_SOURCE_AGENT = "agent"
AVATAR_SOURCE_PROPERTY = "property"

AVATAR_SOURCES = (AVATAR_SOURCE_UPLOAD, AVATAR_SOURCE_AGENT, AVATAR_SOURCE_PROPERTY)


class AssetAvatar(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    """The image chosen to represent one asset."""

    __tablename__ = "asset_avatars"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "project_branch_id",
            "asset_kind",
            "asset_id",
            name="uq_asset_avatar_target",
            postgresql_nulls_not_distinct=True,
        ),
    )

    #: Kept alongside the asset reference so a project delete can cascade and
    #: so listing a project's avatars is one indexed read. Nullable because a
    #: few asset kinds (entities on the world stratum) are not project-scoped.
    project_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=True,
            index=True,
        ),
    )
    #: Branch this avatar belongs to, mirroring every other asset-attached
    #: table. An entity that exists only on a branch must not have its picture
    #: show up on Main, and a branch may re-picture an asset without disturbing
    #: what everyone else sees.
    project_branch_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("project_branches.id", ondelete="CASCADE"),
            nullable=True,
            index=True,
        ),
    )
    asset_kind: str = Field(max_length=64)
    asset_id: uuid.UUID = Field()

    #: Object-storage key holding the bytes. The serve URL is computed from
    #: the asset reference, never stored, so moving storage does not require
    #: rewriting rows.
    object_key: str = Field(max_length=512)
    content_type: str = Field(max_length=64)
    size_bytes: int = Field(default=0)

    #: One of :data:`AVATAR_SOURCES`.
    source: str = Field(default=AVATAR_SOURCE_UPLOAD, max_length=16)
    #: Where an agent or property binding got the image, kept for provenance
    #: so an operator can see why an asset is wearing a particular picture.
    source_ref: Optional[str] = Field(default=None, max_length=2048)

    created_by: Optional[uuid.UUID] = Field(default=None, foreign_key="users.id", index=True)


class AssetAvatarRead(SQLModel):
    """Response payload describing an asset's avatar."""

    model_config = {"from_attributes": True}

    asset_kind: str
    asset_id: uuid.UUID
    url: str
    content_type: str
    size_bytes: int
    source: str
    source_ref: Optional[str]
    updated_at: datetime
