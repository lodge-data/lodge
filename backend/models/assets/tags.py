"""Polymorphic asset tags.

A single row labels one asset of any kind with one ``(label, color)``
pair. Scoped per project; carries ``tenant_id`` for uniform tenant
filtering.

``asset_kind`` is a plain string on the storage row — the write schema
(:class:`AssetTagCreate`) constrains inserts to the canonical
:class:`~backend.modules.assets.AssetKind` enum so a typo client can't
poison the column.
"""

from __future__ import annotations

import re
import uuid
from datetime import datetime
from typing import Optional

from pydantic import field_validator
from sqlalchemy import Column, ForeignKey
from sqlmodel import Field, SQLModel, UniqueConstraint

from backend.models._validators import trim_required
from backend.models.assets.kinds import AssetKind
from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin

_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{3,8}$")


def validate_color_hex(value: Optional[str]) -> Optional[str]:
    """Canonical hex-color validator shared by every tag write path.

    ``None`` and whitespace-only strings coerce to ``None`` (clears the
    column). Anything else must match ``#rgb`` / ``#rrggbb`` /
    ``#rrggbbaa`` and is normalised to lowercase. Raises ``ValueError``
    on a non-hex string so a fuzz-test client gets 422 before the SQL
    runs. Reused from :class:`AssetTagCreate.color` and the bulk
    label-recolor request schema in :mod:`backend.api.tags` so a future
    format change propagates uniformly.
    """
    if value is None:
        return None
    trimmed = value.strip()
    if not trimmed:
        return None
    if not _COLOR_RE.match(trimmed):
        raise ValueError("color must be a hex string like #rgb or #rrggbb")
    return trimmed.lower()


class AssetTag(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    """A single tag attached to one asset."""

    __tablename__ = "asset_tags"
    __table_args__ = (
        UniqueConstraint(
            "project_id",
            "project_branch_id",
            "asset_kind",
            "asset_id",
            "label",
            name="uq_asset_tag_asset_label",
            postgresql_nulls_not_distinct=True,
        ),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
    )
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
    label: str = Field(max_length=128)
    color: Optional[str] = Field(default=None, max_length=32)
    created_by: Optional[uuid.UUID] = Field(default=None, foreign_key="users.id", index=True)


class AssetTagCreate(SQLModel):
    """Request body for ``POST /projects/{project_id}/tags``."""

    asset_kind: AssetKind
    asset_id: uuid.UUID
    label: str = Field(min_length=1, max_length=128)
    color: Optional[str] = Field(default=None, max_length=32)

    @field_validator("label")
    @classmethod
    def _label_not_blank(cls, value: str) -> str:
        return trim_required(value, "label")

    @field_validator("color")
    @classmethod
    def _color_is_hex(cls, value: Optional[str]) -> Optional[str]:
        return validate_color_hex(value)


class AssetTagRead(SQLModel):
    """Response payload for a single tag."""

    model_config = {"from_attributes": True}

    id: uuid.UUID
    project_id: uuid.UUID
    asset_kind: str
    asset_id: uuid.UUID
    label: str
    color: Optional[str]
    created_by: Optional[uuid.UUID]
    created_at: datetime
    updated_at: datetime
