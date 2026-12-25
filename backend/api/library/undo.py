"""Reverse a move atomically only while every item is still where it was moved."""

from __future__ import annotations

import uuid
from collections import defaultdict
from dataclasses import asdict

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlmodel import Session

from backend.api.auth import get_current_user
from backend.api.deps import get_session
from backend.api.library.common import (
    audit,
    folder_or_404,
    refused,
    resolve_items,
    write_context,
)
from backend.api.library.moves import MovePreview
from backend.core.auth.base import AuthUser
from backend.models.assets.folders import AssetFolder, AssetFolderPlacement, AssetShortcut
from backend.modules.library import my_files
from backend.modules.library import operations as library
from backend.modules.library.classification import require_transition_authority
from backend.modules.library.confirmation import confirmation_token
from backend.modules.library.describe import describe_move
from backend.modules.library.schemas import ItemRefIn

router = APIRouter(prefix="/projects/{project_id}/library", tags=["library"])


class MovePosition(ItemRefIn):
    expected_folder_id: uuid.UUID
    restore_folder_id: uuid.UUID


class UndoMove(BaseModel):
    positions: list[MovePosition] = Field(min_length=1, max_length=5000)
    confirmation_token: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    keep_sharing: bool = False


def _position(session: Session, project_id: uuid.UUID, item: MovePosition) -> uuid.UUID | None:
    if item.type == "folder":
        row = session.get(AssetFolder, item.id)
        return row.parent_id if row is not None and row.trashed_at is None else None
    if item.type == "shortcut":
        shortcut = session.get(AssetShortcut, item.id)
        return shortcut.folder_id if shortcut is not None and shortcut.trashed_at is None else None
    placement = session.get(AssetFolderPlacement, (project_id, item.type, item.id))
    return placement.folder_id if placement is not None and placement.trashed_at is None else None


@router.post("/move/undo", status_code=204)
def undo_move(
    request: Request,
    project_id: uuid.UUID,
    body: UndoMove,
    user: AuthUser = Depends(get_current_user),
) -> None:
    with get_session() as session:
        ctx = write_context(session, project_id, user)
        # Same lock as moves, folder edits and trash: validation and all inverse
        # moves share one transaction, including moves back to different folders.
        try:
            library.lock_project_library(session, project_id)
        except library.LibraryError as error:
            raise refused(error) from error
        items = resolve_items(session, ctx, body.positions)
        if len(items) != len(body.positions):
            raise HTTPException(status_code=422, detail="An item may occur only once")
        grouped: dict[uuid.UUID, list[library.ItemRef]] = defaultdict(list)
        for item, position in zip(items, body.positions, strict=True):
            if _position(session, project_id, position) != position.expected_folder_id:
                raise HTTPException(
                    status_code=409, detail="An item moved again. Refresh before undoing."
                )
            folder_or_404(session, ctx, position.restore_folder_id)
            grouped[position.restore_folder_id].append(item)
        results = []
        messages = []
        leaving = entering = 0
        for destination, group in grouped.items():
            crossing = my_files.my_files_crossing(
                session, project_id, ctx.user_id, group, destination
            )
            leaving += crossing.leaving
            entering += crossing.entering
            try:
                result = library.move_items(
                    session,
                    project_id,
                    group,
                    destination,
                    dry_run=True,
                    keep_sharing=body.keep_sharing,
                    actor=user,
                )
            except library.LibraryError as error:
                raise refused(error) from error
            try:
                require_transition_authority(session, project_id, user, result.transitions)
            except PermissionError as error:
                raise HTTPException(status_code=403, detail=str(error)) from error
            results.append(result)
            folder = folder_or_404(session, ctx, destination)
            _, message = describe_move(
                session, project_id, len(group), folder.name, result.transitions, actor=user
            )
            if message:
                messages.append(message)
        preview = MovePreview(
            confirmation_token=confirmation_token(
                "undo-move",
                {
                    "positions": [p.model_dump(mode="json") for p in body.positions],
                    "results": [asdict(r) for r in results],
                    "my_files": {"leaving": leaving, "entering": entering},
                    "keep_sharing": body.keep_sharing,
                },
            ),
            item_count=len(items),
            access_changed_count=sum(r.access_changed_count for r in results),
            message="\n".join(messages) or None,
            leaving_my_files_count=leaving,
            entering_my_files_count=entering,
            destination_name=folder.name if len(grouped) == 1 else None,
        )
        if preview.needs_confirmation and body.confirmation_token != preview.confirmation_token:
            raise HTTPException(
                status_code=409,
                detail={"code": "confirm_access_change", "preview": preview.model_dump()},
            )
        for destination, group in grouped.items():
            try:
                library.move_items(
                    session,
                    project_id,
                    group,
                    destination,
                    keep_sharing=body.keep_sharing,
                    actor=user,
                )
            except library.LibraryError as error:
                raise refused(error) from error
        audit(
            session,
            request,
            ctx,
            "library.move.undo",
            target_type="project",
            target_id=project_id,
            details={"positions": [p.model_dump(mode="json") for p in body.positions]},
        )
        session.commit()
