"""Polymorphic point-in-time snapshots of an asset.

Each row is an immutable record of what an asset looked like at
``created_at``. The ``snapshot`` JSONB blob is opaque to this
layer — each per-kind snapshot recorder decides the
shape. Storage + indexing + version-numbering are generic.

``version_number`` is monotonic per ``(asset_kind, asset_id)``
starting at 1. A database trigger assigns numbers under a per-asset
transaction lock, including versions hidden from the writer.

The ``label`` field is an optional user-supplied tag (``"pre-
review"``, ``"v1.0"``, ``"before-merge"``) so operators can
find a specific snapshot without scrolling through numbered
entries. Labels are not unique — two snapshots of the same
asset can both carry ``"backup"``; callers that need unique
labels enforce it at their layer.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Optional

import sqlalchemy as sa
from sqlalchemy import Column
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, Index, SQLModel, UniqueConstraint

from backend.models.base import ProjectBranchMixin, TenantMixin, UUIDMixin


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class AssetVersion(UUIDMixin, TenantMixin, ProjectBranchMixin, SQLModel, table=True):
    """One point-in-time snapshot of an asset.

    Rows are write-once — ``created_at`` is the canonical
    timestamp, there's no ``updated_at``. Editing a snapshot
    creates a new version instead of mutating an existing row.
    """

    __tablename__ = "asset_versions"
    __table_args__ = (
        UniqueConstraint(
            "asset_kind",
            "asset_id",
            "version_number",
            "project_branch_id",
            name="uq_asset_version_number",
            postgresql_nulls_not_distinct=True,
        ),
        # ``version_number DESC`` must match the migration
        # exactly — the read path is newest-first, so the index
        # is built in reverse order for forward scans. Without
        # ``sa.text(...)`` here, alembic --autogenerate would diff
        # this as an ascending index, silently dropping the
        # DESC-direction one on the next migration regen.
        Index(
            "ix_asset_versions_asset_version_desc",
            "asset_kind",
            "asset_id",
            sa.text("version_number DESC"),
        ),
    )

    asset_kind: str = Field(max_length=64)
    asset_id: uuid.UUID
    version_number: int = Field(
        sa_column=Column(sa.Integer, nullable=False, server_default=sa.FetchedValue())
    )
    snapshot: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False),
    )
    label: Optional[str] = Field(default=None, max_length=256)
    created_by: Optional[uuid.UUID] = Field(default=None, foreign_key="users.id", index=True)
    created_at: datetime = Field(
        default_factory=_utcnow,
        sa_column_kwargs={"nullable": False},
    )


class AssetVersionRead(SQLModel):
    """Full read-model — includes the frozen snapshot blob."""

    model_config = {"from_attributes": True}

    id: uuid.UUID
    asset_kind: str
    asset_id: uuid.UUID
    version_number: int
    snapshot: dict[str, Any]
    label: Optional[str]
    created_by: Optional[uuid.UUID]
    created_at: datetime


class AssetVersionSummary(SQLModel):
    """Lightweight listing row — omits ``snapshot`` so list
    responses don't serialize every frozen blob. History-browser
    UIs hit this for the timeline + fetch the full row on click."""

    model_config = {"from_attributes": True}

    id: uuid.UUID
    asset_kind: str
    asset_id: uuid.UUID
    version_number: int
    label: Optional[str]
    created_by: Optional[uuid.UUID]
    created_at: datetime
