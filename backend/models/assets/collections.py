"""Persistent shared filter snapshots for the project workspace page.

A Collection is a server-backed, project-scoped saved view: a name +
description + the serialized filter / sort / group-by state that
reproduces the gallery view it was saved from. Replaces the
localStorage-only ``useSavedViews`` so a researcher can curate a view
once and have collaborators see it without re-recreating the filter
stack.

Loosely modelled on Foundry's "Collection" surface in Compass —
intentional curation by the team rather than per-user bookmarks (which
remain in :class:`~backend.models.assets.bookmarks.UserAssetBookmark`).
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime
from typing import Any, Optional

import sqlalchemy as sa
from pydantic import field_validator
from sqlalchemy import Column, ForeignKey, Index, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models._validators import trim_required
from backend.models.assets.tags import validate_color_hex
from backend.models.base import ArchiveMixin, TenantMixin, TimestampMixin, UUIDMixin

# Visibility values kept as a string column rather than a SQL enum so
# the migration stays simple and a future "team" or "tenant" tier can
# be added without an ALTER TYPE dance.
VISIBILITY_PRIVATE = "private"
VISIBILITY_PROJECT = "project"
_VALID_VISIBILITIES = frozenset({VISIBILITY_PRIVATE, VISIBILITY_PROJECT})

# Cap the JSONB blob so a malicious caller can't fill the column with
# multi-MB payloads. The frontend's saved-view shape is a flat handful
# of arrays + scalars; 32KB is two orders of magnitude over what real
# usage produces. Depth cap defends against pathological nesting that
# could pessimize the JSONB validator on read.
_MAX_FILTER_STATE_BYTES = 32 * 1024
_MAX_FILTER_STATE_DEPTH = 6


def _validate_filter_state(value: dict[str, Any]) -> dict[str, Any]:
    encoded = json.dumps(value, separators=(",", ":"))
    if len(encoded) > _MAX_FILTER_STATE_BYTES:
        raise ValueError(
            f"filter_state must be at most {_MAX_FILTER_STATE_BYTES} bytes when "
            "encoded as compact JSON"
        )

    def _check_depth(node: Any, current: int) -> None:
        if current > _MAX_FILTER_STATE_DEPTH:
            raise ValueError(f"filter_state nests deeper than {_MAX_FILTER_STATE_DEPTH} levels")
        if isinstance(node, dict):
            for child in node.values():
                _check_depth(child, current + 1)
        elif isinstance(node, list):
            for child in node:
                _check_depth(child, current + 1)

    _check_depth(value, 0)
    return value


class AssetCollection(
    UUIDMixin,
    TimestampMixin,
    TenantMixin,
    ArchiveMixin,
    SQLModel,
    table=True,
):
    """A named, shareable filter snapshot scoped to a project."""

    __tablename__ = "asset_collections"
    # Two partial unique indexes split the name-uniqueness scope by
    # visibility. Project-visible rows must be unique within the
    # project so the team's gallery doesn't render duplicate "View 1"
    # entries authored by different users. Private rows are unique
    # per (project, creator) so two users can each have their own
    # "View 1". Both indexes ignore archived rows so a soft-archived
    # collection doesn't block a fresh name reuse.
    __table_args__ = (
        Index(
            "uq_asset_collection_project_visible_name",
            "project_id",
            "project_branch_id",
            "name",
            unique=True,
            postgresql_where=sa.text("visibility = 'project' AND archived_at IS NULL"),
            postgresql_nulls_not_distinct=True,
        ),
        Index(
            "uq_asset_collection_private_owner_name",
            "project_id",
            "project_branch_id",
            "created_by",
            "name",
            unique=True,
            postgresql_where=sa.text("visibility = 'private' AND archived_at IS NULL"),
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
    name: str = Field(max_length=128, index=True)
    description: Optional[str] = Field(default=None, sa_column=Column(Text))
    color: Optional[str] = Field(default=None, max_length=32)
    filter_state: dict = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False),
    )
    visibility: str = Field(default=VISIBILITY_PROJECT, max_length=16, index=True)
    created_by: uuid.UUID = Field(foreign_key="users.id", index=True)


class AssetCollectionCreate(SQLModel):
    """Request body for ``POST /projects/{project_id}/collections``."""

    name: str = Field(min_length=1, max_length=128)
    description: Optional[str] = Field(default=None, max_length=4096)
    color: Optional[str] = Field(default=None, max_length=32)
    filter_state: dict[str, Any] = Field(default_factory=dict)
    visibility: str = Field(default=VISIBILITY_PROJECT, max_length=16)

    @field_validator("name")
    @classmethod
    def _name_not_blank(cls, value: str) -> str:
        return trim_required(value, "name")

    @field_validator("color")
    @classmethod
    def _color_is_hex(cls, value: Optional[str]) -> Optional[str]:
        return validate_color_hex(value)

    @field_validator("visibility")
    @classmethod
    def _visibility_in_set(cls, value: str) -> str:
        if value not in _VALID_VISIBILITIES:
            raise ValueError(f"visibility must be one of {sorted(_VALID_VISIBILITIES)}")
        return value

    @field_validator("filter_state")
    @classmethod
    def _filter_state_bounded(cls, value: dict[str, Any]) -> dict[str, Any]:
        return _validate_filter_state(value)


class AssetCollectionUpdate(SQLModel):
    """Patch body for ``PATCH /projects/{project_id}/collections/{collection_id}``."""

    name: Optional[str] = Field(default=None, min_length=1, max_length=128)
    description: Optional[str] = Field(default=None, max_length=4096)
    color: Optional[str] = Field(default=None, max_length=32)
    filter_state: Optional[dict[str, Any]] = None
    visibility: Optional[str] = Field(default=None, max_length=16)

    @field_validator("name")
    @classmethod
    def _name_not_blank(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        return trim_required(value, "name")

    @field_validator("color")
    @classmethod
    def _color_is_hex(cls, value: Optional[str]) -> Optional[str]:
        return validate_color_hex(value)

    @field_validator("visibility")
    @classmethod
    def _visibility_in_set(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        if value not in _VALID_VISIBILITIES:
            raise ValueError(f"visibility must be one of {sorted(_VALID_VISIBILITIES)}")
        return value

    @field_validator("filter_state")
    @classmethod
    def _filter_state_bounded(cls, value: Optional[dict[str, Any]]) -> Optional[dict[str, Any]]:
        if value is None:
            return None
        return _validate_filter_state(value)


class AssetCollectionRead(SQLModel):
    """Response payload for a single collection."""

    model_config = {"from_attributes": True}

    id: uuid.UUID
    project_id: uuid.UUID
    name: str
    description: Optional[str]
    color: Optional[str]
    filter_state: dict[str, Any]
    visibility: str
    created_by: uuid.UUID
    created_at: datetime
    updated_at: datetime
    archived_at: Optional[datetime] = None
