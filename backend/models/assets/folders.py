"""Library folder tree, placements, shortcuts and per-person library state.

Folder and placement rows are written only by the ``lodge_library_*`` database
functions, which keep access requirements, the folder visibility summary and
the trash state consistent. These models read them.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import Column, Computed, DateTime, Text, func
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlmodel import Field, SQLModel

from backend.models.base import utcnow


class AssetFolder(SQLModel, table=True):
    __tablename__ = "asset_folders"

    id: uuid.UUID = Field(primary_key=True)
    tenant_id: Optional[uuid.UUID] = None
    project_id: uuid.UUID
    parent_id: Optional[uuid.UUID] = None
    name: str
    # Database-generated lower(name); order by this so the name indexes apply.
    name_key: Optional[str] = Field(
        default=None, sa_column=Column(Text, Computed("lower(name)", persisted=True))
    )
    scope_requirements: list = Field(default_factory=list, sa_column=Column(JSONB, nullable=False))
    markings: list[uuid.UUID] = Field(
        default_factory=list, sa_column=Column(ARRAY(PGUUID(as_uuid=True)), nullable=False)
    )
    access_tuple_id: Optional[uuid.UUID] = None
    own_access_tuple_id: Optional[uuid.UUID] = None
    retained_access_tuple_id: Optional[uuid.UUID] = None
    has_open_content: bool = False
    # "folder", "personal" (a person's My files), "former_members", or
    # "former_member" (a departed person's My files, visible to administrators).
    kind: str = "folder"
    # The person whose My files contains this folder; set throughout that tree.
    owner_user_id: Optional[uuid.UUID] = None
    former_owner_id: Optional[uuid.UUID] = None
    trashed_at: Optional[datetime] = None
    trash_id: Optional[uuid.UUID] = None
    trash_root: bool = False
    purged_at: Optional[datetime] = None
    created_by: Optional[uuid.UUID] = None
    created_at: datetime
    updated_at: datetime


class AssetFolderPlacement(SQLModel, table=True):
    __tablename__ = "asset_folder_placements"

    project_id: uuid.UUID = Field(primary_key=True)
    asset_kind: str = Field(primary_key=True)
    logical_asset_id: uuid.UUID = Field(primary_key=True)
    tenant_id: Optional[uuid.UUID] = None
    folder_id: uuid.UUID
    access_tuple_id: Optional[uuid.UUID] = None
    trashed_at: Optional[datetime] = None
    trash_id: Optional[uuid.UUID] = None
    trash_root: bool = False
    purged_at: Optional[datetime] = None
    placed_by: Optional[uuid.UUID] = None
    placed_at: datetime


class AssetShortcut(SQLModel, table=True):
    __tablename__ = "asset_shortcuts"

    id: uuid.UUID = Field(primary_key=True)
    tenant_id: Optional[uuid.UUID] = None
    project_id: uuid.UUID
    folder_id: uuid.UUID
    target_kind: str
    target_id: uuid.UUID
    name_override: Optional[str] = None
    access_tuple_id: Optional[uuid.UUID] = None
    trashed_at: Optional[datetime] = None
    trash_id: Optional[uuid.UUID] = None
    trash_root: bool = False
    created_by: Optional[uuid.UUID] = None
    created_at: datetime
    updated_at: datetime


class LibraryStar(SQLModel, table=True):
    __tablename__ = "library_stars"

    project_id: uuid.UUID = Field(primary_key=True)
    user_id: uuid.UUID = Field(primary_key=True)
    item_type: str = Field(primary_key=True)
    item_id: uuid.UUID = Field(primary_key=True)
    tenant_id: Optional[uuid.UUID] = None
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False, server_default=func.now()),
    )


class LibraryRecent(SQLModel, table=True):
    __tablename__ = "library_recents"

    project_id: uuid.UUID = Field(primary_key=True)
    user_id: uuid.UUID = Field(primary_key=True)
    item_type: str = Field(primary_key=True)
    item_id: uuid.UUID = Field(primary_key=True)
    tenant_id: Optional[uuid.UUID] = None
    opened_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False, server_default=func.now()),
    )
