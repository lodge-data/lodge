"""Notification-subscription CRUD + the dispatcher-facing matcher.

Two concerns live here:

1. **CRUD**: create / read / update / pause / resume / delete a row.
   Minimal — most of the behavior is at the DB layer (CHECK
   constraints, unique index, CASCADE FKs).

2. **Matching**: ``list_subscriptions_for_event`` finds every active
   subscription that should fire for one incoming DomainEvent. The
   dispatcher will call this per event. It runs the scope
   filter in SQL and the verb filter in Python — verb patterns are
   small lists of strings + prefix-globs, and applying them in
   Python is cheaper than decoding JSONB inside the query.
"""

from __future__ import annotations

import fnmatch
import uuid
from datetime import datetime
from typing import Any, Optional

from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import (
    main_branch_scope_for_person_owned_row,
)
from backend.models.base import utcnow
from backend.models.communications.notification_subscriptions import (
    DELIVERY_CHANNELS,
    NotificationSubscription,
)
from backend.modules.assets.types import AssetKind
from backend.modules.notifications.access import effective_patterns


class UnknownDeliveryError(ValueError):
    """Raised when a caller supplies a delivery channel that isn't in
    :data:`DELIVERY_CHANNELS`. The DB CHECK would reject it anyway;
    this surface catches it before the round trip."""


class DuplicateSubscriptionError(ValueError):
    """Raised when a CRUD helper would create (or rename into) a scope
    tuple already taken by another subscription. The DB unique index
    would raise :class:`IntegrityError` on commit anyway; we catch it
    earlier so the API layer sees a typed domain error with context
    instead of a raw SQLAlchemy exception."""


def _require_valid_delivery(delivery: str) -> None:
    if delivery not in DELIVERY_CHANNELS:
        raise UnknownDeliveryError(
            f"Unknown delivery {delivery!r}. Valid: {', '.join(DELIVERY_CHANNELS)}"
        )


def _validate_verb_patterns(patterns: dict[str, Any]) -> None:
    """JSONB is schema-less, so a caller could stash nonsense like
    ``{"include": "asset.tag.*"}`` (a bare string, not a list). The
    matcher would then iterate over characters and silently drop
    every event. Reject at write time so the stored shape is always
    usable by the dispatcher.

    Permissive on the OUTER dict shape: unknown keys are ignored so
    stored rows remain compatible with additional filter axes. Only
    ``include`` and ``exclude`` are inspected, and both must be lists
    of strings when present."""
    for key in ("include", "exclude"):
        val = patterns.get(key)
        if val is None:
            continue
        if not isinstance(val, list):
            raise ValueError(
                f"verb_patterns[{key!r}] must be a list of strings, got {type(val).__name__}"
            )
        for p in val:
            if not isinstance(p, str):
                raise ValueError(
                    f"verb_patterns[{key!r}] entries must be strings, got {type(p).__name__}"
                )


def create_subscription(
    session: Session,
    *,
    user_id: uuid.UUID,
    project_id: uuid.UUID,
    delivery: str,
    asset_kind: Optional[str] = None,
    asset_id: Optional[uuid.UUID] = None,
    verb_patterns: Optional[dict[str, Any]] = None,
    tenant_id: Optional[uuid.UUID] = None,
) -> NotificationSubscription:
    """Create a new subscription. Idempotent on the scope tuple
    ``(user, project, asset_kind, asset_id, delivery)`` — an
    existing row for the same scope is returned unchanged so a
    caller re-submitting isn't a DB error."""
    _require_valid_delivery(delivery)
    if (asset_kind is None) != (asset_id is None):
        raise ValueError("asset_kind and asset_id must be both set or both None")
    if verb_patterns is not None:
        _validate_verb_patterns(verb_patterns)
    existing = _scoped(
        session,
        user_id=user_id,
        project_id=project_id,
        asset_kind=asset_kind,
        asset_id=asset_id,
        delivery=delivery,
    )
    if existing is not None:
        return existing
    # A subscription says which events a PERSON wants, so it belongs to them
    # and not to whichever branch happened to be checked out when it was
    # created. ``notification_subscriptions`` is Main-only, so writing it from
    # inside a branch is refused at flush -- which killed a pipeline node that
    # had otherwise finished its work, because subscribing the triggering user
    # to the run's outcome is the last thing a run does.
    #
    # Written on Main explicitly. The exemption is narrow on purpose: one row
    # keyed by (user, project, asset, delivery), with no branch-owned data on
    # it, so nothing about the branch leaks into Main by writing it here.
    with main_branch_scope_for_person_owned_row():
        row = NotificationSubscription(
            user_id=user_id,
            project_id=project_id,
            asset_kind=asset_kind,
            asset_id=asset_id,
            delivery=delivery,
            verb_patterns=verb_patterns or {},
            tenant_id=tenant_id,
        )
        session.add(row)
        session.flush()
    return row


def _scoped(
    session: Session,
    *,
    user_id: uuid.UUID,
    project_id: uuid.UUID,
    asset_kind: Optional[str],
    asset_id: Optional[uuid.UUID],
    delivery: str,
) -> Optional[NotificationSubscription]:
    stmt = select(NotificationSubscription).where(
        NotificationSubscription.user_id == user_id,
        NotificationSubscription.project_id == project_id,
        NotificationSubscription.delivery == delivery,
        col(NotificationSubscription.asset_kind).is_(None)
        if asset_kind is None
        else NotificationSubscription.asset_kind == asset_kind,
        col(NotificationSubscription.asset_id).is_(None)
        if asset_id is None
        else NotificationSubscription.asset_id == asset_id,
    )
    return session.scalars(stmt).first()


def get_subscription(
    session: Session, subscription_id: uuid.UUID
) -> Optional[NotificationSubscription]:
    return session.get(NotificationSubscription, subscription_id)


def update_subscription(
    session: Session,
    subscription_id: uuid.UUID,
    *,
    verb_patterns: Optional[dict[str, Any]] = None,
    delivery: Optional[str] = None,
) -> Optional[NotificationSubscription]:
    """Update mutable fields on an existing row. Scope
    (user/project/asset) is immutable — changing scope is "create a
    new subscription + delete the old one" at the API layer."""
    row = session.get(NotificationSubscription, subscription_id)
    if row is None:
        return None
    if delivery is not None:
        _require_valid_delivery(delivery)
        # Pre-check the target scope so a rename into an existing
        # (user, project, asset_*, delivery) tuple surfaces as a
        # typed DuplicateSubscriptionError rather than a raw
        # IntegrityError at commit time. Only the delivery is
        # mutable; scope is otherwise immutable.
        if delivery != row.delivery:
            collision = _scoped(
                session,
                user_id=row.user_id,
                project_id=row.project_id,
                asset_kind=row.asset_kind,
                asset_id=row.asset_id,
                delivery=delivery,
            )
            if collision is not None and collision.id != row.id:
                raise DuplicateSubscriptionError(
                    f"A subscription for delivery={delivery!r} on this scope already exists."
                )
        row.delivery = delivery
    if verb_patterns is not None:
        _validate_verb_patterns(verb_patterns)
        row.verb_patterns = verb_patterns
    session.add(row)
    session.flush()
    return row


def pause_subscription(
    session: Session, subscription_id: uuid.UUID
) -> Optional[NotificationSubscription]:
    row = session.get(NotificationSubscription, subscription_id)
    if row is None:
        return None
    if row.paused_at is None:
        row.paused_at = utcnow()
        session.add(row)
        session.flush()
    return row


def resume_subscription(
    session: Session, subscription_id: uuid.UUID
) -> Optional[NotificationSubscription]:
    row = session.get(NotificationSubscription, subscription_id)
    if row is None:
        return None
    if row.paused_at is not None:
        row.paused_at = None
        session.add(row)
        session.flush()
    return row


def delete_subscription(session: Session, subscription_id: uuid.UUID) -> bool:
    row = session.get(NotificationSubscription, subscription_id)
    if row is None:
        return False
    session.delete(row)
    session.flush()
    return True


def list_user_subscriptions(session: Session, user_id: uuid.UUID) -> list[NotificationSubscription]:
    stmt = (
        select(NotificationSubscription)
        .where(NotificationSubscription.user_id == user_id)
        .order_by(NotificationSubscription.created_at)
    )
    return list(session.scalars(stmt))


def verb_matches_patterns(verb: str, patterns: dict[str, Any]) -> bool:
    """Match a verb string against a verb_patterns JSONB spec.

    Spec shape:
      - ``include``: list of exact verbs or fnmatch-style globs
        (e.g., ``"asset.tag.*"``). Empty/missing ⇒ every verb passes
        the include test.
      - ``exclude``: same shape; an exclude match always wins.

    Empty dict ``{}`` ⇒ match any verb. Shared between the service
    layer and the dispatcher so the filter semantics stay in one place.
    """
    patterns = effective_patterns(patterns)
    exclude = patterns.get("exclude") or []
    for pat in exclude:
        if isinstance(pat, str) and fnmatch.fnmatchcase(verb, pat):
            return False
    include = patterns.get("include") or []
    if not include:
        return True
    for pat in include:
        if isinstance(pat, str) and fnmatch.fnmatchcase(verb, pat):
            return True
    return False


def list_subscriptions_for_event(
    session: Session,
    *,
    project_id: uuid.UUID,
    verb: str,
    asset_kind: Optional[str] = None,
    asset_id: Optional[uuid.UUID] = None,
    at: Optional[datetime] = None,  # noqa: ARG001 — reserved for future scheduling
) -> list[NotificationSubscription]:
    """Return every unpaused subscription that should fire for one
    incoming event. Project-level subscriptions (both asset fields
    NULL) always match any event scoped to the project. Asset-level
    subscriptions match only when ``asset_kind`` + ``asset_id``
    exactly match. Verb patterns apply on top of scope. An entity event
    also fires the subscriptions held on the duplicates merged into that
    entity (``ids_answering_for``), so a merge never silences a watcher of
    the duplicate; a restricted duplicate's watchers are not reached by an
    open survivor's events.

    The dispatcher will call this per event; one DB round-trip plus
    a small in-Python verb filter.
    """
    # Scope filter: project matches AND (asset fields null OR exact
    # match on both). Can't use simple equality with None — col().is_
    # lets us express "IS NULL" in SQL.
    stmt = select(NotificationSubscription).where(
        NotificationSubscription.project_id == project_id,
        col(NotificationSubscription.paused_at).is_(None),
    )
    if asset_kind is not None and asset_id is not None:
        # Imported here: the ontology package imports notifications while it loads.
        from backend.modules.ontology.entity_survivors import ids_answering_for

        watched_ids = (
            ids_answering_for(session, entity_id=asset_id)
            if asset_kind == AssetKind.ENTITY.value
            else [asset_id]
        )
        stmt = stmt.where(
            (col(NotificationSubscription.asset_kind).is_(None))
            | (
                (NotificationSubscription.asset_kind == asset_kind)
                & col(NotificationSubscription.asset_id).in_(watched_ids)
            )
        )
    else:
        # Event isn't scoped to any particular asset — only
        # project-level subscriptions match.
        stmt = stmt.where(col(NotificationSubscription.asset_kind).is_(None))

    rows = list(session.scalars(stmt))
    return [r for r in rows if verb_matches_patterns(verb, r.verb_patterns)]
