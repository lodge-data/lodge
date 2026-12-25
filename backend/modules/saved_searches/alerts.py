"""Saved-search alert evaluation + dispatch.

Scheduler tick (``saved_search_alerts_5m``) iterates enabled
``SavedSearch`` rows, replays each via the OpenSearch service,
diffs the hit set against ``last_seen_asset_ids``, and
fires a notification for each saved-search-with-new-hits tick.

Design choices:

- **Diff-based, not "since-last-run"**. We compare the current
  result-id set against the persisted snapshot rather than asking
  for "matches added since X" because OpenSearch indexes
  asynchronously (CDC) — a "since" filter would silently
  miss assets that materialized in the index after the last tick
  but were created before. Snapshot diff is correct regardless of
  index lag.
- **One notification per saved-search per tick, not per hit**. A
  saved search that suddenly matches 50 new assets shouldn't
  generate 50 inbox rows; the user wants "5 new matches for
  'stale tagged'", not 5 individual pages. The notification's
  ``asset_kind`` + ``asset_id`` reference the FIRST new hit so the
  inbox row has a clickthrough; the full new-hit list lives on
  the DomainEvent payload for the audit trail and a future "see
  all matches" UI.
- **Self-notification, not subscription-mediated**. The user owns
  their saved search; turning ``alert_enabled`` ON is itself the
  opt-in. We bypass the existing notification-subscription matcher
  which would otherwise require the user to also create
  a subscription with verb ``saved_search.alert*``. The DomainEvent
  is still emitted, so a future operator who DOES configure a
  subscription on this verb (e.g. for email/slack delivery) layers
  on top — they just get an extra row, not a missed alert.
- **Per-tick caps**. ``MAX_SEARCHES_PER_TICK`` bounds work the
  scheduler does in one minute (handlers block the tick).
  ``MAX_NEW_HITS_PER_SEARCH`` bounds the payload size — a search
  that suddenly matches 10k new docs lands the first 100 in the
  notification + audit event; the rest get picked up next tick
  via ``last_seen_asset_ids``-driven diff.
- **Fail-isolated per saved search**. One row's evaluation failing
  (e.g. OpenSearch transient error) must not stop the tick.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable, Optional

from sqlalchemy import select as sa_select
from sqlmodel import Session

from backend.models.communications.notifications import (
    Notification,
    notification_event_fields,
)
from backend.models.search.saved_searches import SavedSearch
from backend.modules.events.bus import build_domain_event, publish_and_persist
from backend.modules.search.service import SearchFilters, SearchHit, query

logger = logging.getLogger(__name__)

# Bounds on per-tick work.
MAX_SEARCHES_PER_TICK: int = 50
# Bounds on per-saved-search payload. The leftover diff lands next
# tick because ``last_seen_asset_ids`` is updated to include only
# the hits we actually fired on, leaving the un-fired ones to
# show up as "new" again on the next pass.
MAX_NEW_HITS_PER_SEARCH: int = 100

ALERT_VERB: str = "saved_search.alert"

# Pluggable runner so unit tests can inject a fake without spinning
# up OpenSearch. Production wires through to ``query()``.
SearchRunner = Callable[[Session, SavedSearch], tuple[SearchHit, ...]]


def _default_runner(session: Session, search: SavedSearch) -> tuple[SearchHit, ...]:
    """Run the saved search via the live OpenSearch service.

    Caller-context is "the saved search's owner runs this query"
    so permission scoping mirrors what the user would see in the
    UI. ``is_admin=False`` is intentional even when the owner is
    an admin — saved-search alerts are personal bookmarks, not a
    cross-tenant surveillance tool, so the alert respects the same
    project-membership filter as a regular interactive search.
    """
    raw_filters = search.filters or {}
    filters = SearchFilters(
        kinds=tuple(raw_filters.get("kinds") or ()),
        project_ids=tuple(raw_filters.get("project_ids") or ()),
        owner_ids=tuple(raw_filters.get("owner_ids") or ()),
        tags=tuple(raw_filters.get("tags") or ()),
        glossary_terms=tuple(raw_filters.get("glossary_terms") or ()),
        quality_statuses=tuple(raw_filters.get("quality_statuses") or ()),
        include_archived=bool(raw_filters.get("include_archived") or False),
    )
    result = query(
        session,
        q=search.q or "",
        user_id=search.user_id,
        is_admin=False,
        filters=filters,
        size=200,
        from_=0,
        tenant_id=search.tenant_id,
    )
    return result.hits


@dataclass(frozen=True)
class AlertEvalResult:
    """Outcome of evaluating one saved search.

    ``new_hits`` is the per-search payload — capped at
    ``MAX_NEW_HITS_PER_SEARCH``. ``notified`` is True iff a
    Notification + DomainEvent landed; False when there are no new
    hits (the row's ``last_alert_at`` is unchanged in that case).
    """

    saved_search_id: uuid.UUID
    new_hits: tuple[SearchHit, ...]
    notified: bool


def evaluate_saved_search(
    session: Session,
    search: SavedSearch,
    *,
    runner: Optional[SearchRunner] = None,
    now: Optional[datetime] = None,
) -> AlertEvalResult:
    """Replay one saved search and emit a notification for new hits.

    Mutates ``search.last_seen_asset_ids`` + ``last_alert_at`` on
    success but does NOT commit — caller owns the transaction so
    a tick that processes many rows commits once at the end.

    Returns an :class:`AlertEvalResult` describing what fired so
    the dispatcher can log + accumulate stats.
    """
    runner = runner or _default_runner
    now = now or datetime.now(timezone.utc)
    hits = runner(session, search)
    seen_ids: set[str] = set(search.last_seen_asset_ids or [])
    new_hits = tuple(h for h in hits if h.id not in seen_ids)
    if not new_hits:
        return AlertEvalResult(
            saved_search_id=search.id,
            new_hits=(),
            notified=False,
        )

    # Cap the payload — leftover hits stay un-snapshotted so the
    # next tick picks them up.
    capped = new_hits[:MAX_NEW_HITS_PER_SEARCH]
    first = capped[0]
    payload = {
        "saved_search_id": str(search.id),
        "saved_search_name": search.name,
        "q": search.q,
        "new_hit_count": len(capped),
        "total_new_hits": len(new_hits),
        "new_hits": [
            {
                "id": h.id,
                "kind": h.kind,
                "name": h.name,
                "project_id": h.project_id,
            }
            for h in capped
        ],
    }
    event = build_domain_event(
        actor_id=search.user_id,
        verb=ALERT_VERB,
        asset_kind=first.kind,
        asset_id=_safe_uuid(first.id),
        # Saved-search alerts span projects by design; pin the
        # event's project_id to the first hit's project so the
        # notification row's denormalized project filter has a
        # value, but understand this is "any one project from the
        # match set" — the full payload lists every hit's project.
        project_id=_safe_uuid(first.project_id) if first.project_id else None,
        tenant_id=search.tenant_id,
        payload=payload,
    )
    publish_and_persist(session, event)
    # Direct in-app notification for the saved-search owner —
    # bypasses the subscription matcher so the user doesn't have
    # to also configure a subscription. Subscription-mediated
    # email/slack delivery still layers on top via the existing
    # dispatcher consuming this DomainEvent.
    notif = Notification(
        **notification_event_fields(event), user_id=search.user_id, delivery="in_app"
    )
    session.add(notif)

    # Snapshot = current hit ids MINUS leftover new hits (the uncapped
    # tail). Two correctness properties this preserves:
    #
    # 1. Ids no longer in the result set drop out — saves the JSONB
    #    column from growing without bound on a search whose match
    #    set churns over time.
    # 2. Leftover new hits (beyond MAX_NEW_HITS_PER_SEARCH) stay out
    #    so they surface as "new" again next tick. Without this, a
    #    burst of >100 new matches would silently swallow ids 101..N
    #    forever — the user would only ever hear about the first 100.
    leftover_ids = {h.id for h in new_hits[MAX_NEW_HITS_PER_SEARCH:]}
    current_hit_ids = {h.id for h in hits}
    snapshot = sorted(current_hit_ids - leftover_ids)
    search.last_seen_asset_ids = snapshot
    search.last_alert_at = now
    session.add(search)
    return AlertEvalResult(
        saved_search_id=search.id,
        new_hits=capped,
        notified=True,
    )


def _safe_uuid(value: object) -> Optional[uuid.UUID]:
    """OpenSearch hit ids are stringified UUIDs but the field is
    typed as ``str`` so we coerce defensively. Non-UUID values
    leave the column NULL so the DomainEvent insert doesn't fail
    on a malformed id.

    A NULL ``asset_id`` on the resulting Notification means the
    inbox row has no clickthrough target — a dead-end notification
    is still better than a 500 from the dispatcher, but the
    condition is logged at WARNING so a malformed-index situation
    surfaces in operator logs rather than silently degrading the
    user experience.
    """
    if isinstance(value, uuid.UUID):
        return value
    if not isinstance(value, str):
        return None
    try:
        return uuid.UUID(value)
    except (ValueError, AttributeError):
        if value:
            # Empty string is the documented "no project" sentinel
            # from the search service; only log on real garbage.
            logger.warning(
                "saved-search alerts: dropping malformed UUID hit id %r — "
                "notification will have NULL asset_id",
                value,
            )
        return None


def dispatch_saved_search_alerts(
    session: Session,
    *,
    runner: Optional[SearchRunner] = None,
    now: Optional[datetime] = None,
) -> dict[str, int]:
    """Tick handler — evaluate up to ``MAX_SEARCHES_PER_TICK`` enabled
    saved searches, fail-isolated per row.

    Owns the transaction: commits once when the loop exits cleanly,
    rolls back + re-raises on unhandled exception so the scheduler's
    next write doesn't hit aborted-transaction state. Per-row failures
    are caught + logged and DO NOT abort the loop — but they DO leave
    the session in a state that may need ``rollback()`` for the next
    iteration's fresh read; that rollback is per-row, scoped via a
    SAVEPOINT pattern.
    """
    now = now or datetime.now(timezone.utc)
    stmt = (
        sa_select(SavedSearch)
        .where(SavedSearch.alert_enabled.is_(True))  # type: ignore[attr-defined,union-attr]
        .order_by(
            SavedSearch.last_alert_at.asc().nulls_first(),  # type: ignore[union-attr]
            SavedSearch.id.asc(),  # type: ignore[attr-defined,union-attr]
        )
        .limit(MAX_SEARCHES_PER_TICK)
    )
    rows = list(session.scalars(stmt))
    stats = {
        "searches_considered": len(rows),
        "searches_notified": 0,
        "new_hits_total": 0,
        "failures": 0,
    }
    try:
        for search in rows:
            sp = session.begin_nested()
            try:
                result = evaluate_saved_search(session, search, runner=runner, now=now)
                sp.commit()
                if result.notified:
                    stats["searches_notified"] += 1
                    stats["new_hits_total"] += len(result.new_hits)
            except Exception as exc:  # noqa: BLE001
                sp.rollback()
                stats["failures"] += 1
                logger.warning(
                    "saved-search alert evaluation failed for %s: %s",
                    search.id,
                    exc,
                )
        session.commit()
    except Exception:
        session.rollback()
        raise
    return stats
