"""Per-person Library state (stars, recents) and shortcuts."""

from __future__ import annotations

import uuid
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlmodel import Session, col, select

from backend.api.auth import get_current_user
from backend.api.deps import get_session
from backend.api.library.common import (
    PLACED_KINDS,
    LibraryContext,
    audit,
    folder_or_404,
    read_context,
    refused,
    resolve_items,
    write_context,
)
from backend.core.auth.base import AuthUser
from backend.models.assets.folders import AssetShortcut, LibraryStar
from backend.modules.bookmarks import (
    InvalidBookmarkError,
    bookmark_asset,
    unbookmark_asset,
)
from backend.modules.library import operations as library
from backend.modules.library import views
from backend.modules.library.operations import FOLDER, SHORTCUT, LibraryError
from backend.modules.library.schemas import ItemRefIn

router = APIRouter(prefix="/projects/{project_id}/library", tags=["library"])


class StarRequest(BaseModel):
    items: list[ItemRefIn]
    starred: bool


class StarResult(BaseModel):
    changed: int


class RecentRequest(BaseModel):
    item: ItemRefIn


class ShortcutCreate(BaseModel):
    folder_id: uuid.UUID
    target: ItemRefIn
    name: Optional[str] = Field(default=None, max_length=255)


class ShortcutRename(BaseModel):
    name: Optional[str] = Field(default=None, max_length=255)
    expected_name: str | None = None


class ShortcutOut(BaseModel):
    id: uuid.UUID
    name: Optional[str]
    old_name: Optional[str] = None


def _star(session: Session, ctx: LibraryContext, ref: ItemRefIn, starred: bool) -> bool:
    assert ctx.user_id is not None
    if ref.type in (FOLDER, SHORTCUT):
        existing = session.get(LibraryStar, (ctx.project_id, ctx.user_id, ref.type, ref.id))
        if starred and existing is None:
            session.add(
                LibraryStar(
                    project_id=ctx.project_id,
                    user_id=ctx.user_id,
                    item_type=ref.type,
                    item_id=ref.id,
                    tenant_id=ctx.project.tenant_id,
                )
            )
            return True
        if not starred and existing is not None:
            session.delete(existing)
            return True
        return False
    if starred:
        try:
            bookmark_asset(
                session,
                user_id=ctx.user_id,
                asset_kind=ref.type,
                asset_id=ref.id,
                tenant_id=ctx.project.tenant_id,
            )
        except InvalidBookmarkError as exc:
            raise HTTPException(status_code=404, detail="Item not found") from exc
        return True
    return unbookmark_asset(session, user_id=ctx.user_id, asset_kind=ref.type, asset_id=ref.id)


@router.post("/stars", response_model=StarResult)
def set_stars(
    project_id: uuid.UUID, body: StarRequest, user: AuthUser = Depends(get_current_user)
) -> StarResult:
    with get_session() as session:
        ctx = read_context(session, project_id, user)
        if ctx.user_id is None:
            raise HTTPException(status_code=403, detail="Only people can star items")
        resolve_items(session, ctx, body.items, write=False)
        changed = sum(1 for ref in body.items if _star(session, ctx, ref, body.starred))
        session.commit()
        return StarResult(changed=changed)


@router.post("/recents", status_code=status.HTTP_204_NO_CONTENT)
def record_recent(
    project_id: uuid.UUID, body: RecentRequest, user: AuthUser = Depends(get_current_user)
) -> None:
    with get_session() as session:
        ctx = read_context(session, project_id, user)
        if ctx.user_id is None:
            return
        resolve_items(session, ctx, [body.item], write=False)
        views.record_recent(
            session,
            project_id=project_id,
            tenant_id=ctx.project.tenant_id,
            user_id=ctx.user_id,
            item_type=body.item.type,
            item_id=body.item.id,
        )
        session.commit()


@router.post("/shortcuts", response_model=ShortcutOut, status_code=status.HTTP_201_CREATED)
def create_shortcut(
    request: Request,
    project_id: uuid.UUID,
    body: ShortcutCreate,
    user: AuthUser = Depends(get_current_user),
) -> ShortcutOut:
    """Add a pointer to an item in a folder. It reveals only what the target does."""
    with get_session() as session:
        ctx = write_context(session, project_id, user)
        folder = folder_or_404(session, ctx, body.folder_id)
        if body.target.type == FOLDER:
            target = folder_or_404(session, ctx, body.target.id)
            if target.parent_id is None:
                raise HTTPException(status_code=422, detail="The Library root cannot be a shortcut")
        elif body.target.type == SHORTCUT or body.target.type not in PLACED_KINDS:
            raise HTTPException(status_code=422, detail="This item cannot have a shortcut")
        else:
            resolve_items(session, ctx, [body.target], write=False)
        try:
            shortcut_id = library.create_shortcut(
                session,
                project_id,
                folder.id,
                body.target.type,
                body.target.id,
                body.name,
                actor=ctx.user,
            )
        except LibraryError as error:
            raise HTTPException(status_code=error.status_code, detail=str(error)) from error
        audit(
            session,
            request,
            ctx,
            "library.shortcut.create",
            target_type="shortcut",
            target_id=shortcut_id,
            details={
                "folder_id": str(folder.id),
                "target_type": body.target.type,
                "target_id": str(body.target.id),
            },
        )
        session.commit()
        return ShortcutOut(id=shortcut_id, name=body.name)


@router.patch("/shortcuts/{shortcut_id}", response_model=ShortcutOut)
def rename_shortcut(
    request: Request,
    project_id: uuid.UUID,
    shortcut_id: uuid.UUID,
    body: ShortcutRename,
    user: AuthUser = Depends(get_current_user),
) -> ShortcutOut:
    with get_session() as session:
        ctx = write_context(session, project_id, user)
        try:
            library.lock_project_library(session, project_id)
        except library.LibraryError as error:
            raise refused(error) from error
        shortcut = session.exec(
            select(AssetShortcut).where(
                col(AssetShortcut.id) == shortcut_id, col(AssetShortcut.project_id) == project_id
            )
        ).first()
        if shortcut is None or shortcut.trashed_at is not None:
            raise HTTPException(status_code=404, detail="Shortcut not found")
        old = shortcut.name_override
        if "expected_name" in body.model_fields_set and body.expected_name != old:
            raise HTTPException(
                status_code=409, detail="The name changed. Refresh before renaming."
            )
        try:
            library.rename_shortcut(session, project_id, shortcut_id, body.name, actor=ctx.user)
        except LibraryError as error:
            raise HTTPException(status_code=error.status_code, detail=str(error)) from error
        audit(
            session,
            request,
            ctx,
            "library.shortcut.rename",
            target_type="shortcut",
            target_id=shortcut_id,
            details={"name": body.name},
        )
        session.commit()
        return ShortcutOut(id=shortcut_id, name=body.name, old_name=old)
