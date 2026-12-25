"""User-owned saved-search CRUD endpoints.

Authenticated user reads / writes / deletes their OWN saved
searches. Admin-bypass is intentionally NOT here: admins still
only see their own saved searches via this endpoint, the same
as any other user. Saved searches are personal bookmarks; an
admin viewing other users' bookmarks would be a privacy
oddity, not a feature.

A future ``/admin/users/{id}/saved-searches`` endpoint could
expose them for support / impersonation flows; that remains out
of scope here.
"""

from __future__ import annotations

import logging
import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from backend.api.auth import get_current_user
from backend.api.deps import get_session, parse_actor
from backend.core.auth.base import AuthUser
from backend.models.search.saved_searches import (
    SavedSearch,
    SavedSearchCreate,
    SavedSearchRead,
    SavedSearchUpdate,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/saved-searches", tags=["search"])


class SavedSearchListResponse(BaseModel):
    items: list[SavedSearchRead]


def _to_read(row: SavedSearch) -> SavedSearchRead:
    return SavedSearchRead.model_validate(row)


def _serialize_filters(payload: SavedSearchCreate | SavedSearchUpdate) -> dict:
    """Filters → JSONB-safe dict. ``None`` (field not provided)
    is the caller's responsibility to detect; this helper just
    coerces a present ``SavedSearchFilters`` into a dict with
    UUIDs stringified so JSONB stores them losslessly."""
    if payload.filters is None:
        return {}
    raw = payload.filters.model_dump(mode="json")
    return raw


@router.get("", response_model=SavedSearchListResponse)
def list_saved_searches(
    user: AuthUser = Depends(get_current_user),
) -> SavedSearchListResponse:
    """Return the caller's saved searches, newest-first by
    ``created_at``. Empty list when none — callers don't need
    to special-case 404."""
    user_uuid = parse_actor(user)
    with get_session() as session:
        stmt = (
            select(SavedSearch)
            .where(SavedSearch.user_id == user_uuid)  # type: ignore[arg-type]
            .order_by(SavedSearch.created_at.desc())  # type: ignore[attr-defined]
        )
        rows = list(session.execute(stmt).scalars().all())
        return SavedSearchListResponse(items=[_to_read(r) for r in rows])


@router.post(
    "",
    response_model=SavedSearchRead,
    status_code=status.HTTP_201_CREATED,
)
def create_saved_search(
    body: SavedSearchCreate,
    user: AuthUser = Depends(get_current_user),
) -> SavedSearchRead:
    """Create a saved search owned by the current user. Returns
    409 on (user_id, name) collision so the frontend can prompt
    for a fresh name rather than silently overwriting."""
    user_uuid = parse_actor(user)
    name = body.name.strip()
    if not name:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="name must not be empty",
        )
    row = SavedSearch(
        user_id=user_uuid,
        name=name,
        q=body.q,
        filters=_serialize_filters(body),
    )
    with get_session() as session:
        session.add(row)
        try:
            session.commit()
        except IntegrityError as exc:
            session.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"saved search with name {name!r} already exists",
            ) from exc
        session.refresh(row)
        return _to_read(row)


@router.patch("/{search_id}", response_model=SavedSearchRead)
def update_saved_search(
    search_id: uuid.UUID,
    body: SavedSearchUpdate,
    user: AuthUser = Depends(get_current_user),
) -> SavedSearchRead:
    """Partial update. Owner-only. ``filters`` is replace-not-merge
    when provided — the frontend always sends the full filter
    object, and a deep-merge would surprise the caller on a
    field they intended to clear."""
    user_uuid = parse_actor(user)
    payload = body.model_dump(exclude_unset=True)
    with get_session() as session:
        row = session.get(SavedSearch, search_id)
        if row is None or row.user_id != user_uuid:
            # Ownership mismatch returns 404, not 403, to avoid
            # leaking which IDs exist for other users.
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Saved search not found",
            )
        if "name" in payload:
            cleaned = (payload["name"] or "").strip()
            if not cleaned:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="name must not be empty",
                )
            row.name = cleaned
        if "q" in payload:
            row.q = payload["q"] or ""
        if "filters" in payload:
            # Explicit ``"filters": null`` clears to ``{}`` so callers can
            # drop every filter on a saved search without re-creating it;
            # matches POST semantics where ``filters=None`` lands as ``{}``.
            row.filters = body.filters.model_dump(mode="json") if body.filters is not None else {}
        if "alert_enabled" in payload and body.alert_enabled is not None:
            # Flipping ON resets the seen-set so the next dispatch tick
            # snapshots the current match set + alerts only on subsequent
            # new hits. Without this reset, enabling alerts on an old
            # saved search would page the user on every existing match.
            if body.alert_enabled and not row.alert_enabled:
                row.last_seen_asset_ids = []
                row.last_alert_at = None
            row.alert_enabled = body.alert_enabled
        session.add(row)
        try:
            session.commit()
        except IntegrityError as exc:
            session.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="saved search with that name already exists",
            ) from exc
        session.refresh(row)
        return _to_read(row)


@router.delete("/{search_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_saved_search(
    search_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> None:
    """Owner-only delete. 404 on miss / ownership-mismatch
    (anti-enumeration)."""
    user_uuid = parse_actor(user)
    with get_session() as session:
        row = session.get(SavedSearch, search_id)
        if row is None or row.user_id != user_uuid:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Saved search not found",
            )
        session.delete(row)
        session.commit()
