"""Scrub storyboards: small preview frames packed into sprite sheets per video file.

One row per (file, exact source blob). The storyboard is derived from that
blob alone, so a file whose ``blob_key`` changes reads as having no storyboard
and gets a new row; the superseded row and its packed blob are removed once
the replacement is ready.

``source_key`` deliberately does not end in ``_blob_key``: the branch purge
treats every ``*_blob_key`` value outside the purged branch as a shared
reference to keep, and this row naming a branch file's blob must not keep that
blob alive.

``project_branch_id`` exists only because the unbranched plane's contract
requires the column with a NULL-only check; see ``UNBRANCHED_PLANE_TABLES``.
The row belongs to its file, which already carries the file's branch.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import (
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Integer,
    Text,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import TenantMixin, UUIDMixin, utcnow


class VideoStoryboard(UUIDMixin, TenantMixin, SQLModel, table=True):
    __tablename__ = "video_storyboards"
    __table_args__ = (
        CheckConstraint("project_branch_id IS NULL", name="ck_video_storyboards_unbranched"),
        CheckConstraint(
            "status IN ('pending','ready','failed')", name="ck_video_storyboards_status"
        ),
        CheckConstraint(
            "status <> 'ready' OR (blob_key IS NOT NULL AND manifest IS NOT NULL)",
            name="ck_video_storyboards_ready_has_blob",
        ),
        UniqueConstraint("file_id", "source_key", name="uq_video_storyboards_file_source"),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    )
    # Always NULL; see the module docstring.
    project_branch_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("project_branches.id", ondelete="SET NULL"), nullable=True, index=True
        ),
    )
    file_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("files.id", ondelete="CASCADE"), nullable=False)
    )
    #: The file's ``blob_key`` this storyboard was generated from.
    source_key: str = Field(sa_column=Column(Text, nullable=False))
    status: str = Field(sa_column=Column(Text, nullable=False))
    #: The ready payload without ``status``, plus ``sheets``: ``[offset, length]``
    #: of each JPEG sheet inside the packed blob.
    manifest: Optional[dict[str, Any]] = Field(default=None, sa_column=Column(JSONB, nullable=True))
    blob_key: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    #: Rotated whenever generation is (re)queued; only the worker holding the
    #: current token may finish the row, so a stale queued message cannot
    #: overwrite or delete a newer generation's output.
    generation_token: uuid.UUID = Field(
        default_factory=uuid.uuid4, sa_column=Column(Uuid(), nullable=False)
    )
    attempts: int = Field(default=0, sa_column=Column(Integer, nullable=False, server_default="0"))
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False, server_default=func.now()),
    )
    updated_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False, server_default=func.now()),
    )


__all__ = ["VideoStoryboard"]
