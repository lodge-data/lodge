"""Project-level asset pinning.

A pin marks an asset as "important to this project" — it surfaces in
a sticky section at the top of the project workspace gallery for
every member, regardless of the active grouping or filters. Distinct
from :class:`~backend.models.assets.bookmarks.UserAssetBookmark`,
which is a user-personal star: pins are a team curation signal that
all collaborators see.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import Column, ForeignKey
from sqlmodel import Field, SQLModel, UniqueConstraint

from backend.models.assets.kinds import AssetKind
from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin


class ProjectAssetPin(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    """A polymorphic pin attaching an asset to a project's pinned section."""

    __tablename__ = "project_asset_pins"
    __table_args__ = (
        UniqueConstraint(
            "project_id",
            "project_branch_id",
            "asset_kind",
            "asset_id",
            name="uq_project_asset_pin_target",
            postgresql_nulls_not_distinct=True,
        ),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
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
    sort_order: int = Field(default=0, index=True)
    created_by: Optional[uuid.UUID] = Field(default=None, foreign_key="users.id", index=True)


class ProjectAssetPinCreate(SQLModel):
    """Request body for ``POST /projects/{project_id}/pins``."""

    asset_kind: AssetKind
    asset_id: uuid.UUID
    sort_order: Optional[int] = None


class ProjectAssetPinUpdate(SQLModel):
    """Patch body for ``PATCH /projects/{project_id}/pins/{pin_id}``."""

    sort_order: int


class ProjectAssetPinRead(SQLModel):
    """Response payload for a single pin."""

    model_config = {"from_attributes": True}

    id: uuid.UUID
    project_id: uuid.UUID
    asset_kind: str
    asset_id: uuid.UUID
    sort_order: int
    created_by: Optional[uuid.UUID]
    created_at: datetime
    updated_at: datetime
