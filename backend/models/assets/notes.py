"""Polymorphic per-asset notes (markdown body).

One row per ``(project_id, asset_kind, asset_id)``. The note is the
user's own running markdown about the asset — design decisions,
open questions, anything that doesn't belong in a tag or the asset
itself. A monotonic ``version`` increments on every write so clients
(and future collaborative editors) can detect stale overwrites.

``asset_kind`` is a plain string on the storage row. The write schema
(:class:`AssetNoteUpsert`) constrains it to the
:class:`~backend.modules.assets.AssetKind` enum so a typo client
can't poison the column.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import Column, ForeignKey
from sqlmodel import Field, SQLModel, UniqueConstraint

from backend.models.assets.kinds import AssetKind
from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin


class AssetNote(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    """One markdown note per (project, asset)."""

    __tablename__ = "asset_notes"
    __table_args__ = (
        UniqueConstraint(
            "project_id",
            "project_branch_id",
            "asset_kind",
            "asset_id",
            name="uq_asset_note_asset",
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
    body: str = Field(default="")
    version: int = Field(default=1)
    updated_by: Optional[uuid.UUID] = Field(default=None, foreign_key="users.id", index=True)


class AssetNoteUpsert(SQLModel):
    """Request body for ``PUT /projects/{project_id}/notes``.

    ``if_match_version`` is optional; when provided, the endpoint
    rejects the write with 409 if the stored version has advanced.
    """

    asset_kind: AssetKind
    asset_id: uuid.UUID
    body: str = Field(max_length=65_536)
    if_match_version: Optional[int] = None


class AssetNoteRead(SQLModel):
    """Response payload for a single note."""

    model_config = {"from_attributes": True}

    id: uuid.UUID
    project_id: uuid.UUID
    asset_kind: str
    asset_id: uuid.UUID
    body: str
    version: int
    updated_by: Optional[uuid.UUID]
    created_at: datetime
    updated_at: datetime
