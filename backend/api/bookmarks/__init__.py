"""Per-user asset bookmark endpoints.

PUT    /api/users/me/bookmarks/{asset_kind}/{asset_id}
       Star an asset. Idempotent — repeat calls with the same
       note return the existing row. Body carries an optional
       ``note`` (max 512 chars).

DELETE /api/users/me/bookmarks/{asset_kind}/{asset_id}
       Unstar. Idempotent (returns 204 even if no row existed).

GET    /api/users/me/bookmarks
       Paginated list newest-first, optional ``?asset_kind=``
       filter.

GET    /api/assets/{asset_kind}/{asset_id}/bookmark-status
       Cheap probe for the workspace UI's star icon —
       returns ``{"bookmarked": bool}``.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel, Field

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    parse_actor,
    verify_asset_capability,
    verify_project_export_controls,
)
from backend.core.auth.base import AuthUser
from backend.modules.assets.registry import AssetKind, model_for
from backend.modules.bookmarks import (
    BookmarkAlreadyExistsError,
    InvalidBookmarkError,
    bookmark_asset,
    bookmark_statuses_for_refs,
    is_bookmarked,
    list_user_bookmarks,
    unbookmark_asset,
)

logger = logging.getLogger(__name__)


user_router = APIRouter(prefix="/users/me/bookmarks", tags=["users", "bookmarks"])
asset_router = APIRouter(prefix="/assets", tags=["assets", "bookmarks"])


class BookmarkUpsertRequest(BaseModel):
    note: Optional[str] = Field(default=None, max_length=512)
    update_note: bool = Field(
        default=False,
        description=(
            "When True, replace the stored note on an existing "
            "bookmark. When False (default) and the supplied "
            "note differs from the stored value, the endpoint "
            "returns 409 so the caller can see the existing "
            "note + decide whether to overwrite."
        ),
    )


class BookmarkRead(BaseModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    user_id: uuid.UUID
    asset_kind: str
    asset_id: uuid.UUID
    note: Optional[str]
    created_at: datetime
    updated_at: datetime


class BookmarkStatusResponse(BaseModel):
    bookmarked: bool


def _asset_visible_to_user(
    session,
    *,
    asset_kind: str,
    asset_id: uuid.UUID,
    user: AuthUser,
) -> bool:
    try:
        canonical_kind = AssetKind(asset_kind)
    except ValueError:
        return False
    asset = session.get(model_for(canonical_kind), asset_id)
    project_id = getattr(asset, "project_id", None)
    if asset is None or project_id is None:
        return False
    try:
        verify_asset_capability(
            session,
            project_id=project_id,
            asset_kind=canonical_kind,
            asset_id=asset_id,
            user=user,
            required_capability="asset.read.metadata",
            detail="Asset not found",
        )
        verify_project_export_controls(
            session,
            project_id,
            user=user,
            operation=ProjectPolicyOperation.ASSET_READ_METADATA,
        )
    except HTTPException:
        return False
    return True


@user_router.put("/{asset_kind}/{asset_id}", response_model=BookmarkRead)
def put_bookmark(
    asset_kind: str,
    asset_id: uuid.UUID,
    body: Optional[BookmarkUpsertRequest] = None,
    user: AuthUser = Depends(get_current_user),
) -> BookmarkRead:
    user_id = parse_actor(user)
    note = body.note if body is not None else None
    update_note = body.update_note if body is not None else False
    with get_session() as session:
        if not _asset_visible_to_user(
            session,
            asset_kind=asset_kind,
            asset_id=asset_id,
            user=user,
        ):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Asset not found")
        try:
            row = bookmark_asset(
                session,
                user_id=user_id,
                asset_kind=asset_kind,
                asset_id=asset_id,
                note=note,
                update_note=update_note,
            )
        except InvalidBookmarkError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(exc),
            ) from exc
        except BookmarkAlreadyExistsError as exc:
            # 409: caller must opt into note overwrite.
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        session.commit()
        return BookmarkRead.model_validate(row)


@user_router.delete(
    "/{asset_kind}/{asset_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
)
def delete_bookmark(
    asset_kind: str,
    asset_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> Response:
    """Idempotent unbookmark — returns 204 whether or not a
    row existed. The endpoint is anti-enumeration-safe by
    design: ``unbookmark_asset`` scopes by user_id, so a probe
    for another user's bookmark is structurally impossible."""
    user_id = parse_actor(user)
    with get_session() as session:
        try:
            unbookmark_asset(
                session,
                user_id=user_id,
                asset_kind=asset_kind,
                asset_id=asset_id,
            )
        except InvalidBookmarkError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(exc),
            ) from exc
        session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@user_router.get("", response_model=list[BookmarkRead])
def list_bookmarks(
    asset_kind: Optional[str] = Query(default=None, max_length=64),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    user: AuthUser = Depends(get_current_user),
) -> list[BookmarkRead]:
    user_id = parse_actor(user)
    with get_session() as session:
        rows = list_user_bookmarks(
            session,
            user_id=user_id,
            asset_kind=asset_kind,
            limit=limit,
            offset=offset,
        )
        visible_rows = [
            row
            for row in rows
            if _asset_visible_to_user(
                session,
                asset_kind=row.asset_kind,
                asset_id=row.asset_id,
                user=user,
            )
        ]
        return [BookmarkRead.model_validate(r) for r in visible_rows]


@asset_router.get(
    "/{asset_kind}/{asset_id}/bookmark-status",
    response_model=BookmarkStatusResponse,
)
def get_bookmark_status(
    asset_kind: str,
    asset_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> BookmarkStatusResponse:
    """Cheap existence probe for the workspace UI's star icon.
    Always returns 200 — bad asset_kind returns ``False`` (the
    UI doesn't need to handle 422 for a corrupt URL)."""
    user_id = parse_actor(user)
    with get_session() as session:
        if not _asset_visible_to_user(
            session,
            asset_kind=asset_kind,
            asset_id=asset_id,
            user=user,
        ):
            return BookmarkStatusResponse(bookmarked=False)
        return BookmarkStatusResponse(
            bookmarked=is_bookmarked(
                session,
                user_id=user_id,
                asset_kind=asset_kind,
                asset_id=asset_id,
            )
        )


class BookmarkStatusRef(BaseModel):
    """One asset reference in a batch bookmark-status request."""

    asset_kind: str = Field(min_length=1, max_length=64)
    asset_id: uuid.UUID


class BookmarkStatusBatchRequest(BaseModel):
    """Body for the batch bookmark-status probe.

    ``refs`` is bounded at 200 — matches the workspace listing's
    ``_MAX_LIST_LIMIT`` so a page render that maxes out the asset
    list still gets all bookmark statuses in a single call. Larger
    payloads are a caller bug (the workspace would already be
    paginating); rejecting at 422 is friendlier than degrading the
    SQL with an unbounded IN clause.
    """

    refs: list[BookmarkStatusRef] = Field(default_factory=list, max_length=200)


class BookmarkStatusEntry(BaseModel):
    """One result row in the batch response."""

    asset_kind: str
    asset_id: uuid.UUID
    bookmarked: bool


class BookmarkStatusBatchResponse(BaseModel):
    """Same-order response so clients can ``zip`` against their
    request without keying by composite (kind, id) tuples."""

    statuses: list[BookmarkStatusEntry]


@asset_router.post(
    "/bookmark-statuses",
    response_model=BookmarkStatusBatchResponse,
)
def post_bookmark_statuses(
    body: BookmarkStatusBatchRequest,
    user: AuthUser = Depends(get_current_user),
) -> BookmarkStatusBatchResponse:
    """Batch bookmark-status probe for the workspace UI.

    Replaces N+1 ``GET /assets/{kind}/{id}/bookmark-status`` calls
    when the workspace renders many assets at once. One round-trip,
    one tuple-IN SQL query against the user's bookmark rows.

    Empty ``refs`` returns ``statuses: []`` (no DB call). Unknown
    ``asset_kind`` values resolve to ``False`` rather than 422 —
    matches the single-asset endpoint's "always 200" posture so
    the UI doesn't have to handle a partial-failure shape for what
    is conceptually a probe.

    Response order matches request order — the client can ``zip``
    its asset list against ``statuses`` without re-keying. Behind
    the scenes the helper returns a dict keyed by ``(kind, id)``,
    which we re-walk in input order here.
    """
    user_id = parse_actor(user)
    refs_input: list[tuple[str, uuid.UUID]] = [(r.asset_kind, r.asset_id) for r in body.refs]
    with get_session() as session:
        visible_refs = [
            ref
            for ref in refs_input
            if _asset_visible_to_user(
                session,
                asset_kind=ref[0],
                asset_id=ref[1],
                user=user,
            )
        ]
        statuses = bookmark_statuses_for_refs(
            session,
            user_id=user_id,
            refs=visible_refs,
        )
    # Walk in input order so the client can ``zip`` without keying.
    return BookmarkStatusBatchResponse(
        statuses=[
            BookmarkStatusEntry(
                asset_kind=ref.asset_kind,
                asset_id=ref.asset_id,
                bookmarked=statuses.get((ref.asset_kind, ref.asset_id), False),
            )
            for ref in body.refs
        ]
    )


__all__ = ["asset_router", "user_router"]
