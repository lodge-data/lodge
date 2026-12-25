"""In-app notification inbox endpoints.

Three routes:

- ``GET /api/notifications`` — the logged-in user's in-app inbox.
  ``?unread_only=true`` narrows; ``?limit=`` clamped to [1, 200] by
  FastAPI's Query guard.

- ``POST /api/notifications/read`` — bulk mark-read. Body is a list
  of notification ids; the service filters by the caller's
  ``user_id`` in SQL so a request with another user's id silently
  does nothing (no differential response leaks ownership).

- ``POST /api/notifications/read-all`` — mark every unread in-app
  notification for the caller, optionally bounded by a delivery-time
  snapshot.

No per-notification endpoints — the API is deliberately minimal.
The inbox is bounded by ``limit`` and the client reads the full
page; partial row fetches would be a Ux annoyance for an inbox
that's typically tens of items per user.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel

from backend.api.auth import get_current_user
from backend.api.deps import get_session, parse_actor
from backend.core.auth.base import AuthUser
from backend.modules.notifications import (
    count_unread,
    list_inbox_with_actor,
    mark_all_read,
    mark_read,
    missing_targets,
)

router = APIRouter(prefix="/notifications", tags=["notifications"])


# Per-verb payload allowlist. The inbox surfaces verb + payload so
# the frontend can render verb-aware labels (e.g. "3 new matches for
# stale-tagged"), but a DomainEvent's payload may also carry richer
# context the inbox UI doesn't read — including snapshot data that
# was permission-scoped at write time but lives forever in the row.
#
# Concrete saved_search.alert hazard: ``new_hits[]`` carries
# project_id + asset name for every matched asset. The owner had
# access at search time, but if they're removed from a project
# after the alert fires the payload still surfaces those names.
# Restricting to the keys the formatter actually consumes prunes
# the temporal-access leak without complicating the dispatcher.
#
# Verbs absent from this map pass through unchanged — the existing
# verbs (project.created, asset.tag.added, etc.) emit small
# already-public payloads.
_PAYLOAD_ALLOWLIST: dict[str, frozenset[str]] = {
    # ``saved_search_id`` is included alongside the formatter-consumed
    # keys so the inbox row can drive a clickthrough back to the
    # saved search's match set. The id is a UUID — already owned by
    # the recipient since saved_search.alert is a self-notification
    # (only the saved-search owner ever receives it). No info-leak
    # to add it; surfacing it lets the frontend navigate to
    # /search?saved_search=<id> instead of stranding the user on the
    # inbox row with no way to see what matched.
    "saved_search.alert": frozenset(
        {
            "saved_search_id",
            "saved_search_name",
            "new_hit_count",
            "total_new_hits",
        }
    ),
    # ``comment.mentioned`` payload is intentionally minimal — the
    # frontend renders an inbox row with the body excerpt + a
    # clickthrough to ``/projects/{pid}/{kind}/{asset_id}#comments``.
    # Future payload additions (raw body, mentioned-user list) MUST
    # opt into this allowlist explicitly, which closes the
    # temporal-access hazard if the recipient is removed from the
    # project after the mention fired but before they read the inbox.
    "tenant.signup.credits_failed": frozenset({"signup_id"}),
    "tenant.signup.checkout_failed": frozenset({"signup_id", "plan"}),
    "tenant.usage.threshold": frozenset(
        {"tenant_name", "metric", "threshold", "used", "limit", "billed"}
    ),
    "tenant.invoice.drafted": frozenset({"tenant_name", "invoice_id", "period", "total_microusd"}),
    "tenant.billing.state": frozenset({"tenant_name", "state", "reason"}),
    "tenant.billing.trial_ending": frozenset({"tenant_name", "trial_ends_on", "plan_name"}),
    # Counts and persona names only; the records involved stay on the Checks screen.
    "access.check_failed": frozenset(
        {"title", "message", "severity", "fingerprint", "violations", "drifted"}
    ),
    "comment.mentioned": frozenset(
        {
            "comment_id",
            "asset_kind",
            "asset_id",
            "body_excerpt",
            "mention_count",
        }
    ),
}


def _scrub_payload(verb: str, payload: dict) -> dict:
    allowed = _PAYLOAD_ALLOWLIST.get(verb)
    if allowed is None:
        return payload
    return {k: v for k, v in payload.items() if k in allowed}


class NotificationOut(BaseModel):
    """Per-notification payload for the inbox UI.

    ``verb``, ``payload`` and ``actor_id`` are copied from the source
    ``DomainEvent`` when the notification is written, so the frontend
    can render verb-aware labels ("matched 3 new assets for
    stale-tagged") even after the event was purged with its branch.
    ``actor_display_name`` is joined from users (email NOT exposed,
    consistent with the activity feed).

    ``target_available`` is false when the asset the notification
    points at no longer exists; the inbox keeps the row readable and
    drops the link.
    """

    model_config = {"from_attributes": True}

    id: uuid.UUID
    event_id: uuid.UUID
    delivery: str
    project_id: Optional[uuid.UUID]
    asset_kind: Optional[str]
    asset_id: Optional[uuid.UUID]
    read_at: Optional[datetime]
    delivered_at: datetime
    verb: str
    payload: dict[str, Any]
    actor_id: Optional[uuid.UUID] = None
    actor_display_name: Optional[str] = None
    target_available: bool = True


class NotificationListResponse(BaseModel):
    notifications: list[NotificationOut]
    # GLOBAL unread count across the user's inbox — NOT limited by
    # the response page. Used by the header badge so a user with 25
    # unread items sees "25", not "20" clamped to the page size.
    # Computed by a dedicated count query so we don't silently lie
    # when the page is shorter than the real tail.
    unread_count: int


class NotificationUnreadCountResponse(BaseModel):
    unread_count: int


class MarkReadRequest(BaseModel):
    ids: list[uuid.UUID]


class MarkReadResponse(BaseModel):
    updated: int


@router.get("", response_model=NotificationListResponse)
def list_notifications(
    unread_only: bool = Query(default=False),
    limit: int = Query(default=50, ge=1, le=200),
    user: AuthUser = Depends(get_current_user),
) -> NotificationListResponse:
    user_id = parse_actor(user)
    with get_session() as session:
        pairs = list_inbox_with_actor(
            session,
            user_id=user_id,
            user=user,
            unread_only=unread_only,
            limit=limit,
        )
        missing = missing_targets(session, (n for n, _ in pairs))
        # Global unread count, NOT page-relative. Separate query so
        # it survives the ?limit= and ?unread_only= filters intact.
        total_unread = count_unread(session, user_id, user=user)
        items = [
            NotificationOut(
                id=n.id,
                event_id=n.event_id,
                delivery=n.delivery,
                project_id=n.project_id,
                asset_kind=n.asset_kind,
                asset_id=n.asset_id,
                read_at=n.read_at,
                delivered_at=n.delivered_at,
                verb=n.verb or "",
                payload=_scrub_payload(n.verb or "", n.payload or {}),
                actor_id=n.actor_id,
                actor_display_name=actor_name,
                target_available=(n.asset_kind, n.asset_id) not in missing,
            )
            for n, actor_name in pairs
        ]
        return NotificationListResponse(
            notifications=items,
            unread_count=total_unread,
        )


@router.get("/unread-count", response_model=NotificationUnreadCountResponse)
def get_unread_count(
    user: AuthUser = Depends(get_current_user),
) -> NotificationUnreadCountResponse:
    # A plain ``def``: FastAPI runs it in the threadpool. Every open tab polls
    # this, and synchronous database work inside an ``async def`` holds the
    # event loop, stalling every other request on the replica while it runs.
    user_id = parse_actor(user)
    with get_session() as session:
        return NotificationUnreadCountResponse(
            unread_count=count_unread(session, user_id, user=user)
        )


@router.post("/read", response_model=MarkReadResponse)
def post_mark_read(
    body: MarkReadRequest,
    user: AuthUser = Depends(get_current_user),
) -> MarkReadResponse:
    user_id = parse_actor(user)
    with get_session() as session:
        updated = mark_read(session, user_id, body.ids, user=user)
        session.commit()
        return MarkReadResponse(updated=updated)


class MarkAllReadRequest(BaseModel):
    """Body for ``POST /notifications/read-all``.

    ``before`` is an optional cutoff. When set, only
    notifications delivered AT OR BEFORE this timestamp are
    marked. Default ``None`` means "mark everything currently
    unread."

    Snapshot semantics: a UI rendering "you have 25 unread"
    captures the moment the user clicked the button — the
    operator wants those 25 marked, not whatever arrived during
    the click. Pass the ``delivered_at`` of the newest visible
    notification to lock the operation to that snapshot. Without
    this, a notification arriving between the click and the
    UPDATE would be silently marked-read alongside the visible
    25, which is technically what the user wanted but a UI
    showing "26" right before the click would silently swallow
    the 26th.
    """

    before: Optional[datetime] = None


@router.post("/read-all", response_model=MarkReadResponse)
def post_mark_all_read(
    body: MarkAllReadRequest,
    user: AuthUser = Depends(get_current_user),
) -> MarkReadResponse:
    """Mark all in_app notifications for the caller as read.

    Replaces the "fetch all unread IDs + post them back"
    workflow that the existing ``POST /read`` endpoint would
    require. One round-trip; no race window. ``email`` and
    ``slack`` rows are intentionally NOT touched — those are
    audit-trail artifacts without a "read" UI.
    """
    user_id = parse_actor(user)
    with get_session() as session:
        updated = mark_all_read(session, user_id, before=body.before, user=user)
        session.commit()
        return MarkReadResponse(updated=updated)
