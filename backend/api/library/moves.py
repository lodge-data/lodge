"""Move routes: preview and apply a move, including items leaving My files."""

from __future__ import annotations

import uuid
from dataclasses import asdict
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlmodel import Session

from backend.api.auth import get_current_user
from backend.api.deps import get_session
from backend.api.library.common import (
    LibraryContext,
    audit,
    folder_or_404,
    refused,
    resolve_items,
    write_context,
)
from backend.core.auth.base import AuthUser
from backend.modules.library import my_files
from backend.modules.library import operations as library
from backend.modules.library.classification import require_transition_authority
from backend.modules.library.confirmation import confirmation_token
from backend.modules.library.describe import describe_move
from backend.modules.library.operations import LibraryError
from backend.modules.library.schemas import ItemRefIn

router = APIRouter(prefix="/projects/{project_id}/library", tags=["library"])


class MoveRequest(BaseModel):
    items: list[ItemRefIn]
    destination_id: uuid.UUID
    confirmation_token: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    #: Items leaving My files normally open to the destination's audience; this
    #: keeps their current sharing lists instead.
    keep_sharing: bool = False


class MovedItemOut(BaseModel):
    type: str
    id: uuid.UUID
    from_folder_id: uuid.UUID


class MovePreview(BaseModel):
    confirmation_token: str
    item_count: int
    access_changed_count: int
    message: Optional[str]
    #: Items this move takes out of the caller's My files (they open to the
    #: destination's audience unless keep_sharing) or brings into it (they
    #: become private to the caller).
    leaving_my_files_count: int = 0
    entering_my_files_count: int = 0
    destination_name: Optional[str] = None

    @property
    def needs_confirmation(self) -> bool:
        return bool(
            self.access_changed_count or self.leaving_my_files_count or self.entering_my_files_count
        )


class MoveResult(BaseModel):
    moved: list[MovedItemOut]
    preview: MovePreview


def _move_preview(
    session: Session, ctx: LibraryContext, body: MoveRequest, items: list[library.ItemRef]
) -> MovePreview:
    destination = folder_or_404(session, ctx, body.destination_id)
    crossing = my_files.my_files_crossing(
        session, ctx.project_id, ctx.user_id, items, destination.id
    )
    try:
        dry = library.move_items(
            session,
            ctx.project_id,
            items,
            destination.id,
            dry_run=True,
            keep_sharing=body.keep_sharing,
            actor=ctx.user,
        )
    except LibraryError as error:
        raise refused(error) from error
    try:
        require_transition_authority(session, ctx.project_id, ctx.user, dry.transitions)
    except PermissionError as error:
        raise HTTPException(status_code=403, detail=str(error)) from error
    changed, message = describe_move(
        session, ctx.project_id, len(items), destination.name, dry.transitions, actor=ctx.user
    )
    confirmation = confirmation_token(
        "move",
        {
            "project": ctx.project_id,
            "destination": destination.id,
            "items": [item.as_json() for item in items],
            "result": asdict(dry),
            "my_files": asdict(crossing),
            "keep_sharing": body.keep_sharing,
        },
    )
    return MovePreview(
        confirmation_token=confirmation,
        item_count=len(items),
        access_changed_count=changed,
        message=message,
        leaving_my_files_count=crossing.leaving,
        entering_my_files_count=crossing.entering,
        destination_name=destination.name,
    )


@router.post("/move/preview", response_model=MovePreview)
def preview_move(
    project_id: uuid.UUID, body: MoveRequest, user: AuthUser = Depends(get_current_user)
) -> MovePreview:
    with get_session() as session:
        ctx = write_context(session, project_id, user)
        items = resolve_items(session, ctx, body.items)
        preview = _move_preview(session, ctx, body, items)
        return preview


@router.post("/move", response_model=MoveResult)
def move_items(
    request: Request,
    project_id: uuid.UUID,
    body: MoveRequest,
    user: AuthUser = Depends(get_current_user),
) -> MoveResult:
    with get_session() as session:
        ctx = write_context(session, project_id, user)
        items = resolve_items(session, ctx, body.items)
        preview = _move_preview(session, ctx, body, items)
        if preview.needs_confirmation and body.confirmation_token != preview.confirmation_token:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={"code": "confirm_access_change", "preview": preview.model_dump()},
            )
        try:
            result = library.move_items(
                session,
                project_id,
                items,
                body.destination_id,
                keep_sharing=body.keep_sharing,
                actor=ctx.user,
            )
        except LibraryError as error:
            raise refused(error) from error
        audit(
            session,
            request,
            ctx,
            "library.move",
            target_type="folder",
            target_id=body.destination_id,
            details={
                "items": [{"type": i.type, "id": str(i.id)} for i in items],
                "access_changed": preview.access_changed_count,
                "left_my_files": preview.leaving_my_files_count,
                "entered_my_files": preview.entering_my_files_count,
                "kept_sharing": body.keep_sharing,
            },
        )
        session.commit()
        return MoveResult(
            moved=[
                MovedItemOut(type=m.type, id=m.id, from_folder_id=m.from_folder_id)
                for m in result.moved
            ],
            preview=preview,
        )
