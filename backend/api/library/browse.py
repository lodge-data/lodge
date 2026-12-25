"""Read routes: a folder's contents, the folder tree, Trash, Starred, Recent and search."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal, Optional, cast

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlmodel import Session, col, select

from backend.api.auth import get_current_user
from backend.api.deps import get_session
from backend.api.library.common import (
    LibraryContext,
    folder_or_404,
    parse_folder_param,
    read_context,
)
from backend.core.auth.base import AuthUser
from backend.models.assets.folders import AssetFolder, LibraryStar
from backend.modules.assets import AssetKind
from backend.modules.library import listing, views
from backend.modules.library.items import annotate_assets
from backend.modules.library.paths import FolderIndex
from backend.modules.library.schemas import (
    ChildrenPage,
    FolderCounts,
    FolderKind,
    FolderOut,
    LibraryItem,
    SortKey,
    TreeNode,
)

router = APIRouter(prefix="/projects/{project_id}/library", tags=["library"])


class ItemList(BaseModel):
    items: list[LibraryItem]
    offset: int
    limit: int
    has_more: bool


class CollectionItemList(ItemList):
    folder: FolderOut | None = None


def _folder_out(session: Session, ctx: LibraryContext, folder: AssetFolder) -> FolderOut:
    index = FolderIndex.load(session, ctx.project_id, [folder.id])
    starred = bool(
        ctx.user_id and session.get(LibraryStar, (ctx.project_id, ctx.user_id, "folder", folder.id))
    )
    return FolderOut(
        id=folder.id,
        name=folder.name,
        parent_id=folder.parent_id,
        is_root=folder.parent_id is None,
        restricted=folder.access_tuple_id is not None,
        path=index.path_of(folder.id),
        starred=starred,
        kind=cast(FolderKind, folder.kind),
        in_my_files=folder.owner_user_id is not None,
    )


def _request(
    ctx: LibraryContext,
    sort: SortKey,
    direction: str,
    limit: int,
    offset: int,
    kinds: list[AssetKind] | None,
) -> listing.ListingRequest:
    return listing.ListingRequest(
        project_id=ctx.project_id,
        user_id=ctx.user_id,
        sort=sort,
        direction=direction,
        limit=limit,
        offset=offset,
        kinds=tuple(kinds) if kinds else None,
    )


@router.get("/folders/{folder_id}", response_model=FolderOut)
def get_folder(
    project_id: uuid.UUID, folder_id: str, user: AuthUser = Depends(get_current_user)
) -> FolderOut:
    with get_session() as session:
        ctx = read_context(session, project_id, user)
        folder = folder_or_404(
            session, ctx, parse_folder_param(folder_id), live=False, persist_new_root=True
        )
        return _folder_out(session, ctx, folder)


@router.get("/folders/{folder_id}/children", response_model=ChildrenPage)
def list_folder_children(
    project_id: uuid.UUID,
    folder_id: str,
    sort: SortKey = Query(default="name"),
    direction: Literal["asc", "desc"] = Query(default="asc"),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    kind: Optional[list[AssetKind]] = Query(default=None),
    user: AuthUser = Depends(get_current_user),
) -> ChildrenPage:
    with get_session() as session:
        ctx = read_context(session, project_id, user)
        folder = folder_or_404(session, ctx, parse_folder_param(folder_id), persist_new_root=True)
        request = _request(ctx, sort, direction, limit, offset, kind)
        items, has_more = listing.list_children(session, request, folder.id, user)
        annotate_assets(session, project_id, items)
        return ChildrenPage(
            folder=_folder_out(session, ctx, folder),
            items=items,
            offset=offset,
            limit=limit,
            has_more=has_more,
        )


@router.get("/folders/{folder_id}/counts", response_model=FolderCounts)
def count_folder_children(
    project_id: uuid.UUID,
    folder_id: str,
    kind: Optional[list[AssetKind]] = Query(default=None),
    user: AuthUser = Depends(get_current_user),
) -> FolderCounts:
    with get_session() as session:
        ctx = read_context(session, project_id, user)
        folder = folder_or_404(session, ctx, parse_folder_param(folder_id), persist_new_root=True)
        return listing.folder_counts(session, _request(ctx, "name", "asc", 1, 0, kind), folder.id)


@router.get("/tree", response_model=list[TreeNode])
def list_tree_level(
    project_id: uuid.UUID,
    parent_id: Optional[str] = Query(default=None),
    user: AuthUser = Depends(get_current_user),
) -> list[TreeNode]:
    """The folders directly below ``parent_id`` (the root when omitted)."""
    with get_session() as session:
        ctx = read_context(session, project_id, user)
        parent = folder_or_404(
            session, ctx, parse_folder_param(parent_id or "root"), persist_new_root=True
        )
        rows = session.exec(
            select(AssetFolder)
            .where(*listing.child_folders(parent.id))
            .order_by(col(AssetFolder.name_key), col(AssetFolder.id))
        ).all()
        with_children = {
            row
            for row in session.exec(
                select(AssetFolder.parent_id)
                .where(
                    col(AssetFolder.parent_id).in_([r.id for r in rows]),
                    col(AssetFolder.trashed_at).is_(None),
                )
                .distinct()
            )
        }
        return [
            TreeNode(
                id=row.id,
                name=row.name,
                parent_id=row.parent_id,
                has_children=row.id in with_children,
                restricted=row.access_tuple_id is not None,
                kind=cast(FolderKind, row.kind),
            )
            for row in rows
        ]


def _view_request(ctx: LibraryContext, limit: int, offset: int) -> views.ViewRequest:
    return views.ViewRequest(
        project_id=ctx.project_id,
        user_id=ctx.user_id,
        limit=limit,
        offset=offset,
    )


@router.get("/trash", response_model=ItemList)
def list_library_trash(
    project_id: uuid.UUID,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    user: AuthUser = Depends(get_current_user),
) -> ItemList:
    with get_session() as session:
        ctx = read_context(session, project_id, user)
        items, more = views.list_trash(session, _view_request(ctx, limit, offset))
        return ItemList(items=items, offset=offset, limit=limit, has_more=more)


@router.get("/starred", response_model=ItemList)
def list_library_starred(
    project_id: uuid.UUID,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    user: AuthUser = Depends(get_current_user),
) -> ItemList:
    with get_session() as session:
        ctx = read_context(session, project_id, user)
        if ctx.user_id is None:
            return ItemList(items=[], offset=offset, limit=limit, has_more=False)
        items, more = views.list_starred(session, _view_request(ctx, limit, offset))
        annotate_assets(session, project_id, items)
        return ItemList(items=items, offset=offset, limit=limit, has_more=more)


@router.get("/recent", response_model=ItemList)
def list_library_recent(
    project_id: uuid.UUID,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    user: AuthUser = Depends(get_current_user),
) -> ItemList:
    with get_session() as session:
        ctx = read_context(session, project_id, user)
        if ctx.user_id is None:
            return ItemList(items=[], offset=offset, limit=limit, has_more=False)
        items, more = views.list_recent(session, _view_request(ctx, limit, offset))
        annotate_assets(session, project_id, items)
        return ItemList(items=items, offset=offset, limit=limit, has_more=more)


@router.get("/search", response_model=CollectionItemList)
def search_library(
    project_id: uuid.UUID,
    folder_id: Optional[str] = Query(default=None, max_length=64),
    q: str = Query(default="", max_length=200),
    sort: SortKey = Query(default="name"),
    direction: Literal["asc", "desc"] = Query(default="asc"),
    kind: Optional[list[AssetKind]] = Query(default=None),
    owner_id: Optional[uuid.UUID] = Query(default=None),
    modified_after: Optional[datetime] = Query(default=None),
    modified_before: Optional[datetime] = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    user: AuthUser = Depends(get_current_user),
) -> CollectionItemList:
    with get_session() as session:
        ctx = read_context(session, project_id, user)
        root = (
            folder_or_404(session, ctx, parse_folder_param(folder_id), persist_new_root=True)
            if folder_id
            else None
        )
        filters = views.SearchFilters(
            q=q,
            sort=sort,
            direction=direction,
            folder_id=root.id if root else None,
            kinds=tuple(kind) if kind else None,
            owner_id=owner_id,
            modified_after=modified_after,
            modified_before=modified_before,
        )
        items, more = views.search_library(session, _view_request(ctx, limit, offset), filters)
        annotate_assets(session, project_id, items)
        return CollectionItemList(
            items=items,
            offset=offset,
            limit=limit,
            has_more=more,
            folder=_folder_out(session, ctx, root) if root else None,
        )
