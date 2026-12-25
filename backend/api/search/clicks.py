"""Search click-through ingestion endpoint.

Fires from the frontend when a user clicks a result in the
global search results page. Records one row in
``search_click_events`` so admin analytics can compute per-query
CTR + top-clicked-queries.

Authentication: required. The clicker's user_id is the write
key; anonymous clicks would poison analytics with a shared
pseudo-user. Failures are swallowed at the service layer so a
transient write error never breaks the user's click-through
navigation.
"""

from __future__ import annotations

import logging
import uuid
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from backend.api.auth import get_current_user
from backend.api.deps import get_session, parse_actor
from backend.core.auth.base import AuthUser
from backend.modules.assets import AssetKind
from backend.modules.search.analytics import log_click

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/search/clicks", tags=["search"])


class ClickRequest(BaseModel):
    """Single click event posted from the search results page."""

    q: str = Field(default="", max_length=512)
    clicked_kind: str = Field(max_length=64)
    clicked_id: uuid.UUID
    clicked_rank: int = Field(default=1, ge=1, le=10_000)
    # Optional project scope for future per-project analytics.
    # Ignored today but accepted so the frontend schema can stay
    # stable across future aggregations.
    project_id: Optional[uuid.UUID] = None


@router.post("", status_code=204)
def record_click(
    body: ClickRequest,
    user: AuthUser = Depends(get_current_user),
) -> None:
    """Record one click. 204 on success; 422 when ``clicked_kind``
    doesn't resolve to a known :class:`AssetKind`. The endpoint
    returns no body — the caller fires-and-forgets.

    Non-UUID user identities are rejected upstream by the shared
    ``parse_actor`` helper so the endpoint never receives a
    hostile user_id shape."""
    # Validate kind against the canonical enum so analytics
    # aggregations don't fill up with typos from a future
    # frontend bug. Unknown kind = 422; the endpoint's
    # contract is "kind is an AssetKind value".
    try:
        AssetKind(body.clicked_kind)
    except ValueError as e:
        raise HTTPException(
            status_code=422,
            detail=f"unknown clicked_kind: {body.clicked_kind}",
        ) from e

    actor_id = parse_actor(user)
    with get_session() as session:
        log_click(
            session,
            user_id=actor_id,
            q=body.q,
            clicked_kind=body.clicked_kind,
            clicked_id=body.clicked_id,
            clicked_rank=body.clicked_rank,
        )
        try:
            session.commit()
        except Exception as exc:  # noqa: BLE001
            # A rare constraint violation (e.g. user row deleted
            # mid-request) shouldn't 500 the click endpoint —
            # analytics writes are best-effort.
            logger.warning("Click commit failed: %s", exc)
            session.rollback()
