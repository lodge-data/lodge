"""Per-user asset bookmark model.

One row per (user, asset) starring relationship. Polymorphic
``(asset_kind, asset_id)`` reference like the rest of the
cross-cutting tables. Tenant-scoped via ``TenantMixin`` for
tenant isolation; today the column is populated NULL until
tenant activation, same as every other recently-shipped
table.

Optional free-text ``note`` lets users annotate why they
bookmarked something (e.g., "review for grant Q3 report").
Capped at 512 chars to keep rows lean.
"""

from __future__ import annotations

import uuid
from typing import Optional

from sqlalchemy import Column, ForeignKey, Index, UniqueConstraint
from sqlmodel import Field, SQLModel

from backend.models.base import ProjectBranchMixin, TenantMixin, TimestampMixin, UUIDMixin


class UserAssetBookmark(
    UUIDMixin,
    TimestampMixin,
    TenantMixin,
    ProjectBranchMixin,
    SQLModel,
    table=True,
):
    """One starred-asset row per (user, asset_kind, asset_id)."""

    __tablename__ = "user_asset_bookmarks"
    __table_args__ = (
        UniqueConstraint(
            "user_id",
            "asset_kind",
            "asset_id",
            "project_branch_id",
            name="uq_user_asset_bookmarks_user_asset",
            postgresql_nulls_not_distinct=True,
        ),
        Index(
            "ix_user_asset_bookmarks_user_created",
            "user_id",
            "created_at",
        ),
        Index("ix_user_asset_bookmarks_asset", "asset_kind", "asset_id"),
    )

    user_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
    )
    asset_kind: str = Field(max_length=64, sa_column_kwargs={"nullable": False})
    asset_id: uuid.UUID = Field(sa_column_kwargs={"nullable": False})
    note: Optional[str] = Field(default=None, max_length=512)


__all__ = ["UserAssetBookmark"]
