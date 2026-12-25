"""Per-asset comment model with single-level threading.

Single-level threading via nullable ``parent_id`` self-FK
(Slack-parity reply UX). Service-layer post_comment enforces
depth-1 — a reply-to-a-reply is rejected at write time. The
column itself is just a pointer, so a future "deeper threading"
feature could relax that check without a schema change.

Polymorphic ``(asset_kind, asset_id)`` reference matching the
rest of the cross-cutting tables. ``project_id`` is denormalized
from the asset row at write time so the per-project digest +
activity feed don't have to join through the kind-specific
asset table.

Soft-delete via ``deleted_at``: the row stays for audit + so
the deleted-by-author + deleted-by-admin distinctions can be
rendered in the UI; the body is hidden from non-author /
non-admin readers via the service layer.

ON DELETE SET NULL on the parent_id self-FK so a future hard-
delete admin tool doesn't cascade-blow away child replies — they
stay with parent_id=NULL and the UI renders them as orphaned
top-level rows. Today the soft-delete path keeps the parent row,
so this only matters for an admin hard-delete that we don't
expose via API yet.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import Column, ForeignKey, Index
from sqlmodel import Field, SQLModel

from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin


class AssetComment(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    __tablename__ = "asset_comments"
    __table_args__ = (
        Index(
            "ix_asset_comments_asset_created",
            "asset_kind",
            "asset_id",
            "created_at",
        ),
        Index("ix_asset_comments_project", "project_id"),
        Index("ix_asset_comments_author", "author_id"),
        Index(
            "ix_asset_comments_parent",
            "asset_kind",
            "asset_id",
            "parent_id",
            "created_at",
        ),
        # Covering index for the project-comment-counts
        # endpoint's GROUP BY. Without it the endpoint falls back to
        # a sequential scan on chatty projects — a real DoS surface
        # since a workspace-page render hits it on every load.
        Index(
            "ix_asset_comments_project_count",
            "project_id",
            "deleted_at",
            "asset_kind",
            "asset_id",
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
    asset_kind: str = Field(max_length=64, sa_column_kwargs={"nullable": False})
    asset_id: uuid.UUID = Field(sa_column_kwargs={"nullable": False})
    author_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
    )
    body: str = Field(sa_column_kwargs={"nullable": False})
    edited_at: Optional[datetime] = Field(default=None)
    deleted_at: Optional[datetime] = Field(default=None)
    parent_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("asset_comments.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )


__all__ = ["AssetComment"]
