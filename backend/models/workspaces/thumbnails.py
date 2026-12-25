"""Captured workspace screenshots.

One row per workspace: the most recent real screenshot of its standalone
page, captured by the snapshotter service. This is deliberately NOT the
``AssetThumbnailHint`` path (data-drawn client previews) — the product's
launchpad shows the workspace as it actually renders, and only a browser
can answer what that looks like.

``source_updated_at`` records the workspace's ``updated_at`` at capture
time; a workspace edited since then is stale and shows up in the
snapshotter's pending feed. The image bytes live in object storage under
``object_key``; the row is the index and the freshness ledger.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import Column, DateTime, ForeignKey, UniqueConstraint
from sqlmodel import Field, SQLModel

from backend.models.base import ProjectBranchMixin, TenantMixin, TimestampMixin, UUIDMixin

# Asset kind -> ``workspace_kind`` for every workspace the snapshotter captures.
CAPTURE_KIND_BY_RESOURCE_KIND: dict[str, str] = {
    "app_workspace": "app",
    "network_workspace": "network",
    "ontology_workspace": "ontology",
    "spreadsheet_workspace": "spreadsheet",
}


class WorkspaceThumbnail(
    UUIDMixin,
    TimestampMixin,
    TenantMixin,
    ProjectBranchMixin,
    SQLModel,
    table=True,
):
    __tablename__ = "workspace_thumbnails"
    __table_args__ = (
        # One screenshot per workspace row. Branch copies of a workspace
        # have their own ids, so they naturally get their own captures.
        UniqueConstraint(
            "workspace_kind", "workspace_id", name="uq_workspace_thumbnail_target"
        ),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        )
    )
    workspace_kind: str = Field(max_length=64, index=True)
    workspace_id: uuid.UUID = Field(index=True)
    object_key: str = Field(max_length=512)
    content_type: str = Field(default="image/jpeg", max_length=64)
    width: int = Field(default=0)
    height: int = Field(default=0)
    source_updated_at: datetime = Field(
        sa_column=Column(DateTime(timezone=True), nullable=False)
    )
    captured_at: datetime = Field(
        sa_column=Column(DateTime(timezone=True), nullable=False)
    )
