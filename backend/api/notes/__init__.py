"""Asset-note CRUD endpoints.

Routes:

- ``GET /projects/{project_id}/notes?asset_kind=&asset_id=`` — read
  the one note for that asset (404 if none exists).
- ``PUT /projects/{project_id}/notes`` — upsert body text; increments
  the monotonic ``version``. Pass ``if_match_version`` to opt into
  optimistic concurrency (409 on stale write).
- ``DELETE /projects/{project_id}/notes?asset_kind=&asset_id=`` —
  remove the note. Idempotent (204 even when no row).

Access follows ``verify_project_access`` — non-owners get 404.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlmodel import Session, col, select

from backend.api.auth import get_current_user
from backend.api.deps import get_session, parse_actor, verify_asset_capability
from backend.core.auth.base import AuthUser
from backend.models.assets.notes import AssetNote, AssetNoteRead, AssetNoteUpsert
from backend.modules.assets import AssetKind
from backend.modules.assets.annotation_overlay import is_own, own_first
from backend.modules.assets.entity_merge_targets import (
    answering_asset_ids,
    require_member_writes,
)
from backend.modules.events.bus import build_domain_event, publish_and_persist

router = APIRouter(prefix="/projects/{project_id}/notes", tags=["notes"])


def _find_note(
    session,
    project_id: uuid.UUID,
    asset_kind: AssetKind,
    asset_id: uuid.UUID,
    *,
    for_update: bool = False,
) -> AssetNote | None:
    stmt = (
        select(AssetNote)
        .where(col(AssetNote.project_id) == project_id)
        .where(col(AssetNote.asset_kind) == asset_kind.value)
        .where(col(AssetNote.asset_id) == asset_id)
    )
    if for_update:
        stmt = stmt.with_for_update()
    # A branch reads Main's note beside its own; its own is the one it sees.
    notes = own_first(session.scalars(stmt).all(), key=lambda note: note.asset_id)
    return notes[0] if notes else None


def _read_note(
    session: Session, project_id: uuid.UUID, asset_kind: AssetKind, asset_id: uuid.UUID
) -> AssetNote | None:
    """The note a reader of the asset sees.

    An entity shows its own note, else the note of a duplicate merged into it
    (lowest id first), so a merge never hides a note written on the duplicate.
    Writers keep using ``_find_note``: they act on the id the caller passed.
    """
    answering = answering_asset_ids(session, asset_kind=asset_kind, asset_id=asset_id)
    stmt = (
        select(AssetNote)
        .where(col(AssetNote.project_id) == project_id)
        .where(col(AssetNote.asset_kind) == asset_kind.value)
        .where(col(AssetNote.asset_id).in_(answering))
    )
    by_id = {
        note.asset_id: note
        for note in own_first(session.scalars(stmt).all(), key=lambda n: n.asset_id)
    }
    return next((by_id[entity_id] for entity_id in answering if entity_id in by_id), None)


@router.get("", response_model=AssetNoteRead)
def get_note(
    project_id: uuid.UUID,
    asset_kind: AssetKind,
    asset_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> AssetNoteRead:
    with get_session() as session:
        verify_asset_capability(
            session,
            project_id=project_id,
            asset_kind=asset_kind,
            asset_id=asset_id,
            user=user,
            required_capability="asset.read.metadata",
        )
        note = _read_note(session, project_id, asset_kind, asset_id)
        if note is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Note not found")
        return AssetNoteRead.model_validate(note)


@router.put("", response_model=AssetNoteRead)
def upsert_note(
    project_id: uuid.UUID,
    body: AssetNoteUpsert,
    user: AuthUser = Depends(get_current_user),
) -> AssetNoteRead:
    with get_session() as session:
        verify_asset_capability(
            session,
            project_id=project_id,
            asset_kind=body.asset_kind,
            asset_id=body.asset_id,
            user=user,
            required_capability="asset.write.content",
        )
        actor_id = parse_actor(user)
        # Row-level lock during the read-modify-write so two concurrent
        # writers serialize through the lock instead of racing on version.
        note = _find_note(session, project_id, body.asset_kind, body.asset_id, for_update=True)
        if note is not None and body.if_match_version not in (None, note.version):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Note has been updated — current version {note.version}",
            )
        if note is None or not is_own(note):
            # A branch edits Main's note in its own row, continuing its version.
            note = AssetNote(
                project_id=project_id,
                asset_kind=body.asset_kind.value,
                asset_id=body.asset_id,
                body=body.body,
                version=1 if note is None else note.version + 1,
                updated_by=actor_id,
            )
            session.add(note)
        else:
            note.body = body.body
            note.version += 1
            note.updated_by = actor_id
            session.add(note)
        session.flush()
        publish_and_persist(
            session,
            build_domain_event(
                verb="note.upsert",
                asset_kind=body.asset_kind.value,
                asset_id=body.asset_id,
                project_id=project_id,
                actor_id=actor_id,
                payload={"version": note.version},
            ),
        )
        session.commit()
        session.refresh(note)
        return AssetNoteRead.model_validate(note)


@router.delete("", status_code=status.HTTP_204_NO_CONTENT)
def delete_note(
    project_id: uuid.UUID,
    asset_kind: AssetKind,
    asset_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> None:
    with get_session() as session:
        verify_asset_capability(
            session,
            project_id=project_id,
            asset_kind=asset_kind,
            asset_id=asset_id,
            user=user,
            required_capability="asset.write.content",
        )
        actor_id = parse_actor(user)
        # Delete the note the reader was shown, which may be a merged
        # duplicate's. Other duplicates' notes stay: the reader never saw them.
        note = _read_note(session, project_id, asset_kind, asset_id)
        if note is None:
            return
        if not is_own(note):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="This note belongs to Main; delete it on Main",
            )
        require_member_writes(
            session,
            project_id=project_id,
            asset_kind=asset_kind,
            asset_id=asset_id,
            held_by=[note.asset_id],
        )
        session.delete(note)
        publish_and_persist(
            session,
            build_domain_event(
                verb="note.delete",
                asset_kind=asset_kind.value,
                asset_id=note.asset_id,
                project_id=project_id,
                actor_id=actor_id,
            ),
        )
        session.commit()
