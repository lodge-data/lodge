"""Response shapes for the Library folder browser."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from backend.modules.assets.descriptor import AssetDescriptor

ItemType = Literal["folder", "shortcut", "asset"]
SortKey = Literal["name", "modified", "created", "size", "kind"]
#: "personal" is a person's My files; "former_members" holds departed members'
#: My files, each in a "former_member" folder.
FolderKind = Literal["folder", "personal", "former_members", "former_member"]


class PathSegment(BaseModel):
    id: uuid.UUID
    name: str
    kind: FolderKind = "folder"


class FolderPath(BaseModel):
    """Ancestors from the highest one the caller can see down to the folder itself.

    ``truncated`` is true when a higher ancestor exists that the caller cannot see.
    """

    segments: list[PathSegment]
    truncated: bool = False


class ShortcutTarget(BaseModel):
    type: str
    id: uuid.UUID
    name: str
    folder_id: uuid.UUID | None = None


class LibraryItem(BaseModel):
    """One row of a folder listing, a search, the trash, Starred or Recent."""

    item_type: ItemType
    #: ``folder``, ``shortcut`` or the asset kind. Folder and shortcut ids address the
    #: folder and shortcut rows; an asset id is its logical asset id.
    type: str
    id: uuid.UUID
    name: str
    created_at: datetime
    modified_at: datetime
    starred: bool = False
    #: True when the item carries an access requirement.
    restricted: bool = False
    folder_id: uuid.UUID | None = None
    path: FolderPath | None = None
    asset: AssetDescriptor | None = None
    shortcut: ShortcutTarget | None = None
    folder_kind: FolderKind | None = None
    has_subfolders: bool | None = None
    trashed_at: datetime | None = None
    trash_id: uuid.UUID | None = None
    days_remaining: int | None = None
    #: Complete transfers this item's type supports. Admission enforces the same
    #: declaration, so clients offer exactly these operations.
    transfers: list[Literal["copy", "download"]] = Field(default_factory=list)
    #: Shared with me: when the caller received it and whose My files it came from.
    shared_at: datetime | None = None
    owner_id: uuid.UUID | None = None
    owner_name: str | None = None
    #: The asset's full note, when it has one. Its tags ride on ``asset.tags``.
    note: str | None = None


class FolderOut(BaseModel):
    id: uuid.UUID
    name: str
    parent_id: uuid.UUID | None
    is_root: bool
    restricted: bool
    path: FolderPath
    starred: bool = False
    kind: FolderKind = "folder"
    #: True for the caller's My files and every folder inside it.
    in_my_files: bool = False


class ChildrenPage(BaseModel):
    folder: FolderOut
    items: list[LibraryItem]
    offset: int
    limit: int
    has_more: bool


class FolderCounts(BaseModel):
    folders: int
    items: int


class TreeNode(BaseModel):
    id: uuid.UUID
    name: str
    parent_id: uuid.UUID | None
    has_children: bool
    restricted: bool
    kind: FolderKind = "folder"


class ItemRefIn(BaseModel):
    type: str = Field(min_length=1, max_length=64)
    id: uuid.UUID
