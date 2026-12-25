"""Write routes: create, rename, trash and restore."""

from __future__ import annotations

import uuid
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlmodel import Session, col, select

from backend.api.auth import get_current_user
from backend.api.deps import get_session
from backend.api.library.browse import _folder_out
from backend.api.library.common import (
    LibraryContext,
    actor_id,
    audit,
    folder_or_404,
    item_label,
    refused,
    resolve_items,
    write_context,
)
from backend.api.library.moves import MoveRequest, _move_preview
from backend.core.auth.base import AuthUser
from backend.models.assets.folders import AssetFolder, AssetFolderPlacement, AssetShortcut
from backend.modules.events.bus import build_domain_event, publish_and_persist
from backend.modules.library import operations as library
from backend.modules.library.classification import require_transition_authority
from backend.modules.library.operations import FOLDER, LibraryError
from backend.modules.library.schemas import FolderOut, ItemRefIn

router = APIRouter(prefix="/projects/{project_id}/library", tags=["library"])


class FolderCreate(BaseModel):
    parent_id: Optional[uuid.UUID] = None
    name: str = Field(min_length=1, max_length=255)


class FolderRename(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    expected_name: str | None = None


class FolderRenamed(BaseModel):
    folder: FolderOut
    old_name: str


class PathsCreate(BaseModel):
    parent_id: Optional[uuid.UUID] = None
    paths: list[str] = Field(min_length=1, max_length=20000)


class PathsCreated(BaseModel):
    folders: dict[str, uuid.UUID]


class TrashRequest(BaseModel):
    items: list[ItemRefIn]
    empty_folders_only: bool = False


class TrashedOut(BaseModel):
    type: str
    id: uuid.UUID
    trash_id: uuid.UUID


class TrashResult(BaseModel):
    trashed: list[TrashedOut]


class RestoreRequest(BaseModel):
    trash_ids: list[uuid.UUID] = Field(min_length=1, max_length=5000)


class RestoreDestinationRequest(RestoreRequest):
    destination_id: uuid.UUID | None = None
    confirmation_token: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    keep_sharing: bool = False


class RestoreResult(BaseModel):
    restored: list[ItemRefIn]


class DeleteResult(BaseModel):
    deleted: int


@router.post("/folders", response_model=FolderOut, status_code=status.HTTP_201_CREATED)
def create_folder(
    request: Request,
    project_id: uuid.UUID,
    body: FolderCreate,
    user: AuthUser = Depends(get_current_user),
) -> FolderOut:
    with get_session() as session:
        ctx = write_context(session, project_id, user)
        parent = folder_or_404(session, ctx, body.parent_id or "root")
        try:
            folder_id = library.create_folder(
                session, project_id, parent.id, body.name, actor=ctx.user
            )
        except LibraryError as error:
            raise refused(error) from error
        audit(
            session,
            request,
            ctx,
            "library.folder.create",
            target_type="folder",
            target_id=folder_id,
            details={"name": body.name.strip(), "parent_id": str(parent.id)},
        )
        session.commit()
        return _folder_out(session, ctx, folder_or_404(session, ctx, folder_id))


@router.post("/folders/paths", response_model=PathsCreated, status_code=status.HTTP_201_CREATED)
def create_folder_paths(
    request: Request,
    project_id: uuid.UUID,
    body: PathsCreate,
    user: AuthUser = Depends(get_current_user),
) -> PathsCreated:
    """Create the folders of a dropped directory tree, for an upload."""
    with get_session() as session:
        ctx = write_context(session, project_id, user)
        parent = folder_or_404(session, ctx, body.parent_id or "root")
        try:
            created = library.ensure_paths(
                session, project_id, parent.id, body.paths, actor=ctx.user
            )
        except LibraryError as error:
            raise refused(error) from error
        audit(
            session,
            request,
            ctx,
            "library.folder.upload_tree",
            target_type="folder",
            target_id=parent.id,
            details={"folders": len(created)},
        )
        session.commit()
        return PathsCreated(folders=created)


@router.patch("/folders/{folder_id}", response_model=FolderRenamed)
def rename_folder(
    request: Request,
    project_id: uuid.UUID,
    folder_id: uuid.UUID,
    body: FolderRename,
    user: AuthUser = Depends(get_current_user),
) -> FolderRenamed:
    with get_session() as session:
        ctx = write_context(session, project_id, user)
        try:
            library.lock_project_library(session, project_id)
        except library.LibraryError as error:
            raise refused(error) from error
        folder = folder_or_404(session, ctx, folder_id)
        if folder.parent_id is None:
            raise HTTPException(status_code=422, detail="The Library root cannot be renamed")
        old_name = folder.name
        if body.expected_name is not None and body.expected_name != old_name:
            raise HTTPException(
                status_code=409, detail="The name changed. Refresh before renaming."
            )
        try:
            library.rename_folder(session, project_id, folder.id, body.name, actor=ctx.user)
        except LibraryError as error:
            raise refused(error) from error
        audit(
            session,
            request,
            ctx,
            "library.folder.rename",
            target_type="folder",
            target_id=folder.id,
            details={"old_name": old_name, "name": body.name.strip()},
        )
        session.commit()
        session.expire_all()
        return FolderRenamed(
            folder=_folder_out(session, ctx, folder_or_404(session, ctx, folder_id)),
            old_name=old_name,
        )


@router.post("/trash", response_model=TrashResult)
def trash_items(
    request: Request,
    project_id: uuid.UUID,
    body: TrashRequest,
    user: AuthUser = Depends(get_current_user),
) -> TrashResult:
    with get_session() as session:
        ctx = write_context(session, project_id, user)
        items = resolve_items(session, ctx, body.items)
        names = {(i.type, i.id): item_label(session, i) for i in items}
        try:
            trashed = library.trash_items(
                session, project_id, items, actor=ctx.user, require_empty=body.empty_folders_only
            )
        except LibraryError as error:
            raise refused(error) from error
        actor = actor_id(user)
        for entry in trashed:
            if entry.type in (FOLDER, library.SHORTCUT):
                continue
            publish_and_persist(
                session,
                build_domain_event(
                    verb="asset.archive",
                    asset_kind=entry.type,
                    asset_id=entry.id,
                    project_id=project_id,
                    actor_id=actor,
                ),
            )
        audit(
            session,
            request,
            ctx,
            "library.trash",
            target_type="folder",
            target_id=None,
            details={
                "items": [{"type": k[0], "id": str(k[1]), "name": v} for k, v in names.items()]
            },
        )
        session.commit()
        return TrashResult(
            trashed=[TrashedOut(type=t.type, id=t.id, trash_id=t.trash_id) for t in trashed]
        )


def _authorize_trash(
    session: Session, ctx: LibraryContext, trash_ids: list[uuid.UUID]
) -> list[ItemRefIn]:
    """The trash roots named by ``trash_ids``, each visible and changeable to the caller."""
    found: list[ItemRefIn] = []
    wanted = set(trash_ids)
    for folder in session.exec(
        select(AssetFolder).where(
            col(AssetFolder.trash_id).in_(wanted),
            col(AssetFolder.project_id) == ctx.project_id,
            col(AssetFolder.trash_root).is_(True),
        )
    ):
        found.append(ItemRefIn(type=FOLDER, id=folder.id))
    for placement in session.exec(
        select(AssetFolderPlacement).where(
            col(AssetFolderPlacement.trash_id).in_(wanted),
            col(AssetFolderPlacement.project_id) == ctx.project_id,
            col(AssetFolderPlacement.trash_root).is_(True),
        )
    ):
        found.append(ItemRefIn(type=placement.asset_kind, id=placement.logical_asset_id))
    for shortcut in session.exec(
        select(AssetShortcut).where(
            col(AssetShortcut.trash_id).in_(wanted),
            col(AssetShortcut.project_id) == ctx.project_id,
            col(AssetShortcut.trash_root).is_(True),
        )
    ):
        found.append(ItemRefIn(type=library.SHORTCUT, id=shortcut.id))
    if len(found) != len(wanted):
        raise HTTPException(status_code=404, detail="Item not found in the trash")
    # Trashed assets are archived rows; this checks the caller may change each one.
    resolve_items(session, ctx, found)
    return found


@router.post("/trash/restore", response_model=RestoreResult)
def restore_items(
    request: Request,
    project_id: uuid.UUID,
    body: RestoreDestinationRequest,
    user: AuthUser = Depends(get_current_user),
) -> RestoreResult:
    with get_session() as session:
        ctx = write_context(session, project_id, user)
        roots = _authorize_trash(session, ctx, body.trash_ids)
        if body.destination_id is not None:
            folder_or_404(session, ctx, body.destination_id)
        with session.begin_nested():
            try:
                result = library.restore_trash(session, project_id, body.trash_ids, actor=ctx.user)
            except LibraryError as error:
                raise refused(error) from error
            try:
                require_transition_authority(session, project_id, ctx.user, result.transitions)
            except PermissionError as error:
                raise HTTPException(status_code=403, detail=str(error)) from error
            if body.destination_id is not None:
                move = MoveRequest(
                    items=roots,
                    destination_id=body.destination_id,
                    confirmation_token=body.confirmation_token,
                    keep_sharing=body.keep_sharing,
                )
                items = resolve_items(session, ctx, roots)
                preview = _move_preview(session, ctx, move, items)
                if (
                    preview.needs_confirmation
                    and body.confirmation_token != preview.confirmation_token
                ):
                    raise HTTPException(
                        status_code=409,
                        detail={"code": "confirm_access_change", "preview": preview.model_dump()},
                    )
                try:
                    library.move_items(
                        session,
                        project_id,
                        items,
                        body.destination_id,
                        keep_sharing=body.keep_sharing,
                        actor=ctx.user,
                    )
                except LibraryError as error:
                    raise refused(error) from error
            restored = result.restored
            actor = actor_id(user)
            for entry in restored:
                if entry.type in (FOLDER, library.SHORTCUT):
                    continue
                publish_and_persist(
                    session,
                    build_domain_event(
                        verb="asset.restore",
                        asset_kind=entry.type,
                        asset_id=entry.id,
                        project_id=project_id,
                        actor_id=actor,
                    ),
                )
            audit(
                session,
                request,
                ctx,
                "library.restore",
                target_type="folder",
                target_id=None,
                details={
                    "trash_ids": [str(t) for t in body.trash_ids],
                    "items": len(restored),
                    "destination_id": str(body.destination_id) if body.destination_id else None,
                    "kept_sharing": body.keep_sharing,
                },
            )
        session.commit()
        return RestoreResult(restored=[ItemRefIn(type=r.type, id=r.id) for r in restored])


@router.post("/trash/delete", response_model=DeleteResult)
def delete_forever(
    request: Request,
    project_id: uuid.UUID,
    body: RestoreRequest,
    user: AuthUser = Depends(get_current_user),
) -> DeleteResult:
    with get_session() as session:
        ctx = write_context(session, project_id, user)
        _authorize_trash(session, ctx, body.trash_ids)
        deleted = library.delete_forever(session, project_id, body.trash_ids, actor=ctx.user)
        audit(
            session,
            request,
            ctx,
            "library.delete_forever",
            target_type="folder",
            target_id=None,
            details={"trash_ids": [str(t) for t in body.trash_ids], "items": deleted},
        )
        session.commit()
        return DeleteResult(deleted=deleted)


@router.post("/trash/empty", response_model=DeleteResult)
def empty_trash(
    request: Request, project_id: uuid.UUID, user: AuthUser = Depends(get_current_user)
) -> DeleteResult:
    with get_session() as session:
        ctx = write_context(session, project_id, user)
        roots = [
            *session.exec(
                select(AssetFolder.trash_id).where(
                    col(AssetFolder.project_id) == project_id,
                    col(AssetFolder.trash_root).is_(True),
                    col(AssetFolder.purged_at).is_(None),
                )
            ),
            *session.exec(
                select(AssetFolderPlacement.trash_id).where(
                    col(AssetFolderPlacement.project_id) == project_id,
                    col(AssetFolderPlacement.trash_root).is_(True),
                    col(AssetFolderPlacement.purged_at).is_(None),
                )
            ),
            *session.exec(
                select(AssetShortcut.trash_id).where(
                    col(AssetShortcut.project_id) == project_id,
                    col(AssetShortcut.trash_root).is_(True),
                )
            ),
        ]
        # Batches holding anything the caller cannot read or change stay for
        # someone who can, or for the retention sweep.
        blocked = library.unchangeable(session, project_id, trash_ids=roots)
        roots = [root for root in roots if root not in blocked]
        deleted = library.delete_forever(session, project_id, roots, actor=ctx.user) if roots else 0
        audit(
            session,
            request,
            ctx,
            "library.empty_trash",
            target_type="folder",
            target_id=None,
            details={"items": deleted},
        )
        session.commit()
        return DeleteResult(deleted=deleted)
