"""Notification dispatcher — converts DomainEvents into Notification rows.

Runs as a scheduled worker, not an inline event-bus subscriber. Reasons:

- DomainEvents persist to the DB in the request transaction; a
  worker reading from ``domain_events`` is decoupled from the
  request path and survives the request crashing post-flush.
- The dispatch write needs its own session + transaction. Sharing
  the request session risks a business-op rollback wiping the
  notification too, which is backwards — the event was real, the
  notification should land.
- Scheduled cadence is fine for the perceptual latency of
  "you have 1 new notification" (tens of seconds is the SaaS norm).

Idempotency comes from the ``uq_notification_event_user_delivery``
unique constraint — ``INSERT ... ON CONFLICT DO NOTHING`` makes
re-runs of the worker cheap + safe.

``in_app`` delivery persists a notification row. ``email`` and
``slack`` rows are persisted as queued delivery records for their
channel workers.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta, timezone
from typing import Iterable, Optional

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlmodel import Session, col, select

from backend.core.auth.base import AuthUser
from backend.models.communications.notification_subscriptions import NotificationSubscription
from backend.models.communications.notifications import (
    Notification,
    notification_event_fields,
)
from backend.models.events.domain_events import DomainEvent
from backend.modules.notifications.access import (
    RecipientAccess,
    notification_scope_columns,
    visible_inbox_ids,
    visible_notification_clause,
)
from backend.modules.notifications.subscriptions import (
    list_subscriptions_for_event,
)

logger = logging.getLogger(__name__)

# How far back the sweep looks on each tick. Events older than this
# that slipped past (worker offline, dispatch bug, etc.) won't get
# picked up here — a separate backfill task handles those. Keeps the
# hot-path query tight.
DEFAULT_LOOKBACK = timedelta(hours=1)

# Verbs whose notifications are owner-only — the emitting module
# writes a direct in_app row and the subscription matcher must NOT
# fan out to other users' subscriptions, even wildcard ones.
# Saved-search alerts are the canonical case: the saved search is
# a personal bookmark, so the alert belongs solely to its owner.
# Comment mentions extend the same pattern: the mentions module
# writes one Notification per @mentioned user directly, and a third
# party with a wildcard subscription on the project must not see
# other people's mention notifications. The activity-feed reader
# in :mod:`backend.modules.activity.service` consults the same set
# to scrub these verbs from project-wide feeds — both leak surfaces
# close on one constant.
OWNER_ONLY_VERBS: frozenset[str] = frozenset(
    {
        "saved_search.alert",
        "comment.mentioned",
        # Tenant usage and invoice notices go to the administrators the
        # metering module addresses directly, never to subscribers.
        "tenant.signup.credits_failed",
        "tenant.signup.checkout_failed",
        "tenant.usage.threshold",
        "tenant.invoice.drafted",
        "tenant.billing.state",
        "tenant.billing.trial_ending",
        # Decision cards are addressed by the input-request module to the
        # people who can answer them; the answer may carry what the person
        # typed, so neither verb fans out to subscribers.
        "agent.input_requested",
        "agent.input_answered",
        "agent.input_dismissed",
        # Persona check alerts go to the people the check addresses, who hold
        # access.check; a subscriber without it must not learn of them.
        "access.check_failed",
        # A sign-in request is addressed to the one teammate asked, and its
        # answer to the people who asked; nobody else is told.
        "connector.login.requested",
        "connector.login.request_resolved",
    }
)


def _recent_events(
    session: Session,
    *,
    since: datetime,
    limit: int,
) -> list[DomainEvent]:
    stmt = (
        select(DomainEvent)
        .where(col(DomainEvent.emitted_at) >= since)
        .order_by(col(DomainEvent.emitted_at).asc(), col(DomainEvent.id).asc())
        .limit(limit)
    )
    return list(session.scalars(stmt))


def _persist_notifications_for_event(
    session: Session,
    event: DomainEvent,
    subscriptions: Iterable[NotificationSubscription],
    access_by_user: dict[uuid.UUID, RecipientAccess] | None = None,
) -> int:
    """Bulk INSERT ... ON CONFLICT DO NOTHING for all matching subs.
    Returns the number of rows actually inserted (skips dupes from
    prior ticks). One round-trip per event.

    Skips events without ``project_id`` — dispatch only routes
    project-scoped events. ``project.deleted`` (which sets project_id
    to NULL) is intentionally excluded; its payload carries the
    project id for audit but the project is gone and no
    subscriptions could match anyway.

    Owner-only verbs (``saved_search.alert``, ``comment.mentioned``)
    bypass the subscription matcher entirely: the emitting module
    writes a direct in_app row for each intended recipient. For
    saved-search alerts the recipient is the search's owner; for
    comment mentions the recipients are the @-mentioned users. In
    either case, subscription-based fanout would let an operator
    with a wildcard pattern (``saved_search.alert*``,
    ``comment.*``) on the same project see other users' personal
    notifications — that's a leak surface, not a feature.
    """
    if event.project_id is None:
        return 0
    if event.verb in OWNER_ONLY_VERBS:
        return 0
    # Skip the actor — an in-app feed of "you renamed the project"
    # is noise, not signal. Filter here rather than in the SQL so
    # the rule applies uniformly across future delivery channels.
    access_by_user = {} if access_by_user is None else access_by_user
    subscriptions = list(subscriptions)
    for sub in subscriptions:
        if sub.user_id not in access_by_user:
            access_by_user[sub.user_id] = RecipientAccess(session, sub.user_id)
    rows = [
        {
            **notification_event_fields(event),
            "id": uuid.uuid4(),
            "user_id": sub.user_id,
            "delivery": sub.delivery,
        }
        for sub in subscriptions
        if sub.user_id != event.actor_id and access_by_user[sub.user_id].allows_row(event)
    ]
    return persist_person_owned_notifications(session, rows)


def persist_person_owned_notifications(
    session: Session,
    rows: Sequence[Mapping[str, object]],
) -> int:
    """Bulk-insert notification rows; they land on Main from any checkout.

    Notifications are in ``UNBRANCHED_PLANE_TABLES``, so the branch guards
    neither stamp nor refuse them. ``index_elements`` must name all four
    columns of ``uq_notification_event_user_delivery`` (NULLS NOT DISTINCT,
    so the always-NULL branch column still collides and re-runs of the
    worker stay idempotent); a three-column spec matches no constraint.
    """
    if not rows:
        return 0
    stmt = (
        pg_insert(Notification)
        .values([{**row, "project_branch_id": None} for row in rows])
        .on_conflict_do_nothing(
            index_elements=["event_id", "user_id", "delivery", "project_branch_id"]
        )
    )
    result = session.execute(stmt)
    return result.rowcount or 0


def dispatch_recent_events(
    session: Session,
    *,
    lookback: timedelta = DEFAULT_LOOKBACK,
    event_limit: int = 1000,
) -> dict[str, int]:
    """Dispatch every event in the lookback window that doesn't yet
    have a matching notification row.

    Returns a stats dict ``{events_scanned, notifications_created}``
    so the scheduler can log meaningful output + the test suite can
    assert behavior.

    **Commit semantics**: this function owns the transaction. On
    success it commits exactly once at the end (or rolls back when
    no rows landed, to release read locks). On ANY exception inside
    the loop it rolls back before re-raising — so the scheduler's
    downstream ``session.commit()`` on task-state rows doesn't hit
    an aborted-transaction error. Contrast :func:`dispatch_event_now`
    which does NOT commit; call-site responsibility is asymmetric by
    design because this one runs as a standalone scheduled job.

    The ON CONFLICT DO NOTHING semantics make this safe to call on
    overlapping windows — already-dispatched events produce zero new
    rows.
    """
    since = datetime.now(timezone.utc) - lookback
    events = _recent_events(session, since=since, limit=event_limit)
    total_inserted = 0
    access_by_user: dict[uuid.UUID, RecipientAccess] = {}
    try:
        for event in events:
            subs = list_subscriptions_for_event(
                session,
                project_id=event.project_id,
                verb=event.verb,
                asset_kind=event.asset_kind,
                asset_id=event.asset_id,
            )
            if not subs:
                continue
            inserted = _persist_notifications_for_event(session, event, subs, access_by_user)
            total_inserted += inserted
        if total_inserted:
            session.commit()
        else:
            # Nothing to commit, but release any read locks we held.
            session.rollback()
    except Exception:
        # A transient DB error mid-loop would otherwise leave the
        # session in an aborted-transaction state; the scheduler's
        # next write would fail with "current transaction is aborted".
        # Explicit rollback first, then re-raise so the task runner
        # still sees the error + logs it.
        session.rollback()
        raise
    return {
        "events_scanned": len(events),
        "notifications_created": total_inserted,
    }


def dispatch_event_now(session: Session, event: DomainEvent) -> int:
    """One-shot dispatch for a specific event. Used by tests and by
    any caller that wants synchronous delivery. Returns the number
    of notification rows actually inserted (zero when no matching
    subs, zero when dispatch has already happened — both cases are
    indistinguishable at the call site but also equivalent in
    outcome).

    Does NOT commit — caller owns the transaction. Lets the
    scheduled worker loop over many events and commit once.
    """
    if event.project_id is None:
        return 0
    subs = list_subscriptions_for_event(
        session,
        project_id=event.project_id,
        verb=event.verb,
        asset_kind=event.asset_kind,
        asset_id=event.asset_id,
    )
    return _persist_notifications_for_event(session, event, subs)


def count_unread(session: Session, user_id: uuid.UUID, *, user: AuthUser | None = None) -> int:
    """Total unread in-app notifications for a user. NOT bounded by
    the inbox page size — this is what the header badge needs to
    report. Counts only ``delivery=in_app`` (email/slack rows are
    audit-only, never surfaced in the inbox UI).

    Kept as a dedicated call rather than deriving from list_inbox's
    page slice so the badge doesn't silently clamp to the page
    size (25 unread + page 20 would incorrectly show "20")."""
    table = Notification.__table__  # type: ignore[attr-defined]
    columns = notification_scope_columns()
    stmt = (
        sa.select(*columns, sa.func.count())
        .where(
            table.c.user_id == user_id,
            table.c.delivery == "in_app",
            table.c.read_at.is_(None),
        )
        .group_by(*columns)
    )
    # The recipient owns this inbox across checkouts, including historical
    # branch-stamped deliveries (see ``list_inbox``).
    rows = session.execute(stmt.execution_options(include_all_project_branches=True)).all()
    if not rows:
        return 0
    policy = RecipientAccess(session, user_id, user)
    if policy.user is None:
        return 0
    scopes = [tuple(row[:-1]) for row in rows]
    policy.prepare(scopes)
    return sum(int(row[-1]) for row, scope in zip(rows, scopes) if policy.allows(*scope))


def list_inbox(
    session: Session,
    user_id: uuid.UUID,
    *,
    unread_only: bool = False,
    limit: int = 50,
    user: AuthUser | None = None,
) -> list[Notification]:
    """Per-user in-app inbox. Newest-first, delivery filtered to
    ``in_app`` (email/slack rows are audit only, not inbox items)."""
    ids = visible_inbox_ids(session, user_id, unread_only=unread_only, limit=limit, user=user)
    if not ids:
        return []
    stmt = (
        select(Notification)
        .where(col(Notification.id).in_(ids))
        .order_by(col(Notification.delivered_at).desc(), col(Notification.id).desc())
    )
    # The recipient owns this inbox across checkouts, including historical
    # branch-stamped deliveries. Branch provenance is not inbox ownership.
    return list(session.scalars(stmt.execution_options(include_all_project_branches=True)))


def list_inbox_with_actor(
    session: Session,
    user_id: uuid.UUID,
    *,
    unread_only: bool = False,
    limit: int = 50,
    user: AuthUser | None = None,
) -> list[tuple[Notification, Optional[str]]]:
    """Same shape as :func:`list_inbox`, paired with the actor's display
    name so the inbox renders attribution ("By Mark · 5m ago") without
    N+1 lookups. ``display_name`` is ``None`` for system events.

    Everything else the inbox renders is on the notification itself, so
    a notification whose event was purged with its branch still reads.
    """
    # Lazy import to avoid a notifications↔users module-level cycle
    # at startup (User imports models.base which transitively pulls
    # notification subscription model).
    from backend.models.access.users import User

    ids = visible_inbox_ids(session, user_id, unread_only=unread_only, limit=limit, user=user)
    if not ids:
        return []
    stmt = (
        select(Notification, User.display_name)
        .outerjoin(User, User.id == Notification.actor_id)  # type: ignore[arg-type]
        .where(col(Notification.id).in_(ids))
        .order_by(col(Notification.delivered_at).desc(), col(Notification.id).desc())
    )
    return [(n, name) for n, name in session.execute(stmt).all()]


def missing_targets(
    session: Session, notifications: Iterable[Notification]
) -> set[tuple[str, uuid.UUID]]:
    """The ``(asset_kind, asset_id)`` targets that no longer exist.

    A notification can outlive what it points at (an asset deleted, or
    created on a branch that was purged); the inbox keeps the row and
    drops the link. A soft-deleted asset counts as gone. One query per
    asset kind on the page; kinds the asset registry does not know are
    assumed present.
    """
    from backend.modules.assets.registry import model_for

    wanted: dict[str, set[uuid.UUID]] = {}
    for n in notifications:
        if n.asset_kind and n.asset_id:
            wanted.setdefault(n.asset_kind, set()).add(n.asset_id)
    missing: set[tuple[str, uuid.UUID]] = set()
    for kind, ids in wanted.items():
        try:
            model = model_for(kind)
        except (KeyError, ValueError):
            continue
        present = select(model.id).where(model.id.in_(ids))  # type: ignore[attr-defined]
        if hasattr(model, "deleted_at"):
            present = present.where(model.deleted_at.is_(None))  # type: ignore[attr-defined]
        found = set(session.scalars(present.execution_options(include_all_project_branches=True)))
        missing.update((kind, asset_id) for asset_id in ids - found)
    return missing


def mark_read(
    session: Session,
    user_id: uuid.UUID,
    notification_ids: list[uuid.UUID],
    *,
    now: Optional[datetime] = None,
    user: AuthUser | None = None,
) -> int:
    """Stamp ``read_at = now`` on each notification owned by the user.
    Returns the number of rows actually updated (skips already-read
    + unowned). Owner check is cheap — we only UPDATE rows where
    user_id matches, so a bad id silently no-ops rather than leaking
    success/failure signal."""
    # Caller owns the transaction — this helper flushes to make the
    # rowcount meaningful (the session sees the UPDATE immediately),
    # but does not commit. Matches the flush-not-commit pattern used
    # across the rest of backend/modules/notifications/.
    if not notification_ids:
        return 0
    from sqlalchemy import update

    stamp = now or datetime.now(timezone.utc)
    notifications = Notification.__table__
    stmt = (
        # Core UPDATE deliberately uses recipient ownership, not ambient
        # checkout. Only read_at can change; branch-owned event data is untouched.
        update(notifications)
        .where(
            visible_notification_clause(
                session,
                user_id,
                user,
                conditions=(
                    notifications.c.id.in_(notification_ids),
                    notifications.c.read_at.is_(None),
                    notifications.c.delivery == "in_app",
                ),
            ),
            notifications.c.user_id == user_id,
            notifications.c.delivery == "in_app",
            notifications.c.id.in_(notification_ids),
            notifications.c.read_at.is_(None),
        )
        .values(read_at=stamp)
    )
    result = session.execute(stmt)
    session.flush()
    return result.rowcount or 0


def mark_all_read(
    session: Session,
    user_id: uuid.UUID,
    *,
    before: Optional[datetime] = None,
    now: Optional[datetime] = None,
    user: AuthUser | None = None,
) -> int:
    """Stamp ``read_at = now`` on every unread in-app notification
    owned by the user. Returns the count actually updated.

    A "Mark all as read" UI normally has to fetch all unread IDs
    and post them back; that introduces a race where notifications
    landing between fetch + mark stay unread silently. This
    helper does the work in one round-trip and avoids the race.

    ``before`` is an optional cutoff — only notifications
    delivered AT OR BEFORE this timestamp are marked. Default
    None means "no upper bound; mark everything currently
    unread." Callers that want strict snapshot semantics ("mark
    everything visible to the user when they clicked the button,
    not stuff that arrived after") pass the timestamp from their
    last list response.

    in_app only — ``email`` and ``slack`` rows are audit-trail
    artifacts that don't have a "read" UI; their ``read_at`` is
    intentionally never stamped. Same posture as :func:`list_inbox`
    and :func:`count_unread`.

    Caller owns the transaction. Flush-not-commit pattern matches
    :func:`mark_read`."""
    from sqlalchemy import update

    stamp = now or datetime.now(timezone.utc)
    notifications = Notification.__table__
    conditions = [notifications.c.read_at.is_(None), notifications.c.delivery == "in_app"]
    if before is not None:
        conditions.append(notifications.c.delivered_at <= before)
    # As in mark_read, update person-owned delivery state across checkouts.
    stmt = update(notifications).where(
        visible_notification_clause(session, user_id, user, conditions=conditions),
        notifications.c.user_id == user_id,
        notifications.c.delivery == "in_app",
        notifications.c.read_at.is_(None),
    )
    if before is not None:
        stmt = stmt.where(notifications.c.delivered_at <= before)
    stmt = stmt.values(read_at=stamp)
    # Core writes do not synchronize loaded ORM objects. The caller commits
    # (expiring them) before any inbox re-read, as both API endpoints do.
    result = session.execute(stmt)
    session.flush()
    return result.rowcount or 0
