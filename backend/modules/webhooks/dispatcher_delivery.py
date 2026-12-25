"""Webhook event delivery sweep implementation."""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlmodel import Session, col, select

from backend.models.communications.webhook_deliveries import WebhookDelivery
from backend.models.communications.webhook_subscriptions import WebhookSubscription
from backend.models.events.domain_events import DomainEvent
from backend.modules.webhooks.dispatcher_security import _canonical_body, _send_url_is_safe, _sign
from backend.modules.webhooks.dispatcher_types import (
    _RETRYABLE_4XX,
    MAX_SEND_ATTEMPTS,
    DispatchResult,
    HttpPoster,
    HttpxPoster,
)
from backend.modules.webhooks.service import decrypt_secret, subscriptions_for_event

logger = logging.getLogger(__name__)
WEBHOOK_DELIVERY_LAST_ERROR_MAX_LENGTH = 1024


def dispatch_recent_events(
    session: Session,
    *,
    poster: HttpPoster,
    lookback_seconds: int = 86_400,
    now: Optional[datetime] = None,
    event_limit: int = 500,
    per_request_timeout_seconds: float = 10.0,
) -> DispatchResult:
    """One sweeper tick. Caller owns the session commit semantics
    — this function commits internally after each
    sub-event-attempt so a failure halfway through the tick
    doesn't lose earlier successes.

    ``lookback_seconds`` defaults to 24 hours. The dispatcher is
    idempotent via the (subscription_id, event_id) uniqueness constraint,
    so a generous overlap is safer than a tight scheduler-cadence window:
    a paused worker or delayed manual run should not silently miss real
    domain events.
    """
    current = now or datetime.now(timezone.utc)
    since = current - timedelta(seconds=lookback_seconds)
    result = DispatchResult()

    events = list(
        session.scalars(
            select(DomainEvent)
            .where(DomainEvent.emitted_at >= since)
            .order_by(col(DomainEvent.emitted_at).asc())
            .limit(event_limit)
        ).all()
    )
    result.considered = len(events)

    for event in events:
        matches = subscriptions_for_event(
            session,
            verb=event.verb,
            project_id=event.project_id,
            tenant_id=event.tenant_id,
        )
        for sub in matches:
            delivery = _upsert_delivery_row(session, sub=sub, event=event)
            if delivery is None:
                # Uniqueness conflict on a row already sent (2xx or
                # 4xx-terminal). Skip — the scheduler should never
                # re-deliver a terminal row.
                continue
            # Poison check: if the row has already hit MAX_SEND_ATTEMPTS
            # without a terminal status we don't keep hammering. Admin
            # UI surfaces these for force-retry.
            if delivery.attempt_count >= MAX_SEND_ATTEMPTS:
                result.poisoned += 1
                continue

            result.attempted += 1
            _attempt_send(
                session,
                delivery=delivery,
                sub=sub,
                event=event,
                poster=poster,
                timeout_seconds=per_request_timeout_seconds,
                result=result,
            )
            try:
                session.commit()
            except Exception:
                # Per-row failure of the bookkeeping write shouldn't
                # poison subsequent deliveries in the same tick.
                logger.exception(
                    "webhook delivery bookkeeping commit failed for sub=%s event=%s",
                    sub.id,
                    event.id,
                )
                session.rollback()
                # Drop every ORM-cached row from this iteration so
                # the next iteration's upsert + select starts clean —
                # without this an expired ``delivery`` from the
                # rolled-back write could be re-consulted and trip a
                # DetachedInstanceError on some SQLAlchemy configs.
                session.expire_all()

    return result


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _upsert_delivery_row(
    session: Session,
    *,
    sub: WebhookSubscription,
    event: DomainEvent,
) -> Optional[WebhookDelivery]:
    """Return the delivery row to operate on — either a fresh one
    (insert succeeded) or the existing row (reopened for retry).
    Returns ``None`` when the existing row is terminal (``sent_at``
    is set) — the dispatcher never re-fires a completed delivery.
    """
    # INSERT ... ON CONFLICT DO NOTHING gives us "got the row or
    # somebody else did." Tenant + URL denormalized from the sub
    # so history rows are readable without a JOIN even after
    # parent rows are deleted.
    stmt = (
        pg_insert(WebhookDelivery)
        .values(
            id=uuid.uuid4(),
            tenant_id=sub.tenant_id,
            subscription_id=sub.id,
            event_id=event.id,
            url=sub.url,
            attempt_count=0,
        )
        .on_conflict_do_nothing(constraint="uq_webhook_delivery_sub_event")
    )
    session.execute(stmt)
    session.flush()

    existing = session.scalars(
        select(WebhookDelivery).where(
            WebhookDelivery.subscription_id == sub.id,
            WebhookDelivery.event_id == event.id,
        )
    ).first()
    if existing is None:
        # Shouldn't happen given the insert above — defensive log.
        logger.error(
            "webhook delivery upsert returned no row for sub=%s event=%s",
            sub.id,
            event.id,
        )
        return None
    if existing.sent_at is not None:
        # Terminal row — skip.
        return None
    return existing


def _attempt_send(
    session: Session,
    *,
    delivery: WebhookDelivery,
    sub: WebhookSubscription,
    event: DomainEvent,
    poster: HttpPoster,
    timeout_seconds: float,
    result: DispatchResult,
) -> None:
    """POST the payload + stamp the delivery row with outcome."""
    # Send-time SSRF re-check. Register-time validator passed DNS
    # names through; this is the guard that closes the rebinding
    # TOCTOU. A URL that currently resolves to a private IP is
    # refused + stamped as a terminal client error so the admin
    # UI flags the sub.
    if not _send_url_is_safe(sub.url):
        delivery.last_status_code = None
        delivery.last_error = _delivery_error("url resolves to private/loopback/link-local")
        delivery.sent_at = datetime.now(timezone.utc)
        delivery.attempt_count = delivery.attempt_count + 1
        result.permanent_failures += 1
        session.add(delivery)
        return

    payload = {
        "event_id": str(event.id),
        "verb": event.verb,
        "actor_id": str(event.actor_id) if event.actor_id else None,
        "project_id": str(event.project_id) if event.project_id else None,
        "asset_kind": event.asset_kind,
        "asset_id": str(event.asset_id) if event.asset_id else None,
        "emitted_at": event.emitted_at.isoformat() if event.emitted_at else None,
        "payload": event.payload or {},
    }
    canonical = _canonical_body(payload)
    plaintext_secret = decrypt_secret(sub.secret)
    signature = _sign(canonical, plaintext_secret)
    headers = {
        "Content-Type": "application/json",
        "User-Agent": "Lodge-Webhooks/1.0",
        "X-Lodge-Event-Id": str(event.id),
        "X-Lodge-Timestamp": datetime.now(timezone.utc).isoformat(),
        "X-Lodge-Signature": signature,
    }
    outcome = poster.post(
        sub.url,
        raw_body=canonical,
        json_body=payload,
        headers=headers,
        timeout_seconds=timeout_seconds,
    )

    delivery.attempt_count = delivery.attempt_count + 1
    delivery.last_status_code = outcome.status_code
    delivery.last_error = _delivery_error(outcome.error)

    if outcome.status_code is not None and 200 <= outcome.status_code < 300:
        delivery.sent_at = datetime.now(timezone.utc)
        result.sent += 1
    elif (
        outcome.status_code is not None
        and 400 <= outcome.status_code < 500
        and outcome.status_code not in _RETRYABLE_4XX
    ):
        delivery.sent_at = datetime.now(timezone.utc)
        result.permanent_failures += 1
    else:
        # Transient — leave sent_at NULL so next tick retries.
        result.transient_failures += 1
    session.add(delivery)


# ---------------------------------------------------------------------------
# Public helpers consumed by the scheduled task registry
# ---------------------------------------------------------------------------


def tick(
    session: Session,
    *,
    poster: Optional[HttpPoster] = None,
) -> DispatchResult:
    """Thin entry point the scheduler invokes. Callers that want
    custom tuning (tests) can call :func:`dispatch_recent_events`
    directly."""
    return dispatch_recent_events(
        session,
        poster=poster or HttpxPoster(),
    )


def _delivery_error(value: str | None) -> str | None:
    if not value:
        return None
    return str(value)[:WEBHOOK_DELIVERY_LAST_ERROR_MAX_LENGTH]


__all__ = [
    "WEBHOOK_DELIVERY_LAST_ERROR_MAX_LENGTH",
    "dispatch_recent_events",
    "tick",
    "_attempt_send",
    "_delivery_error",
    "_upsert_delivery_row",
]
