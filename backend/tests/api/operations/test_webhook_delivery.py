"""Integration tests for the webhook delivery dispatcher."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

import pytest
from sqlmodel import Session, select

from backend.models.communications.webhook_deliveries import WebhookDelivery
from backend.models.communications.webhook_subscriptions import WebhookSubscription
from backend.models.events.domain_events import DomainEvent
from backend.modules.webhooks.dispatcher import (
    MAX_SEND_ATTEMPTS,
    WEBHOOK_DELIVERY_LAST_ERROR_MAX_LENGTH,
    PostResult,
    dispatch_recent_events,
)
from backend.modules.webhooks.service import encrypt_secret

pytestmark = pytest.mark.integration


@dataclass
class FakePoster:
    """Records every POST call; returns the pre-programmed script
    of :class:`PostResult` in order. Last result repeats if the
    script runs out."""

    responses: list[PostResult] = field(default_factory=list)
    calls: list[dict[str, Any]] = field(default_factory=list)

    def post(
        self,
        url: str,
        *,
        raw_body: bytes,
        json_body: dict[str, Any],
        headers: dict[str, str],
        timeout_seconds: float,
    ) -> PostResult:
        self.calls.append(
            {
                "url": url,
                "raw_body": raw_body,
                "json_body": json_body,
                "headers": headers,
            }
        )
        if not self.responses:
            return PostResult(status_code=200)
        if len(self.calls) <= len(self.responses):
            return self.responses[len(self.calls) - 1]
        return self.responses[-1]


_SECRET = "sentinel-sixteen-chars-at-minimum"


def _seed_sub(
    db_session: Session,
    user_id: uuid.UUID,
    *,
    patterns: list[str],
    name: str = "probe",
    url: str = "https://example.com/hook",
    enabled: bool = True,
    project_id: uuid.UUID | None = None,
) -> WebhookSubscription:
    row = WebhookSubscription(
        user_id=user_id,
        project_id=project_id,
        name=name,
        url=url,
        secret=encrypt_secret(_SECRET),
        event_patterns=patterns,
        enabled=enabled,
    )
    db_session.add(row)
    db_session.commit()
    db_session.refresh(row)
    return row


def _seed_event(
    db_session: Session,
    *,
    verb: str,
    project_id: uuid.UUID | None = None,
) -> DomainEvent:
    row = DomainEvent(
        verb=verb,
        project_id=project_id,
        payload={"probe": True},
        emitted_at=datetime.now(timezone.utc),
    )
    db_session.add(row)
    db_session.commit()
    db_session.refresh(row)
    return row


class TestDispatch:
    def test_happy_path_posts_and_marks_sent(
        self,
        db_session: Session,
        admin_user,
    ) -> None:
        sub = _seed_sub(db_session, admin_user.id, patterns=["asset.*"])
        event = _seed_event(db_session, verb="asset.archived")
        poster = FakePoster(responses=[PostResult(status_code=200)])

        result = dispatch_recent_events(db_session, poster=poster)

        assert result.sent == 1
        assert result.attempted == 1  # regression: attempted was 0 pre-fix
        assert len(poster.calls) == 1
        call = poster.calls[0]
        assert call["url"] == sub.url
        # Contract: the signature must match a fresh HMAC over the
        # EXACT bytes passed as ``raw_body`` — the bytes that hit
        # the wire. Receivers compute HMAC over the request body
        # and compare against ``X-Lodge-Signature``, so the
        # raw_body ⇄ signature invariant is load-bearing.
        expected_sig = base64.b64encode(
            hmac.new(_SECRET.encode(), call["raw_body"], hashlib.sha256).digest()
        ).decode()
        assert call["headers"]["X-Lodge-Signature"] == expected_sig
        assert call["headers"]["X-Lodge-Event-Id"] == str(event.id)
        # raw_body is JSON-parseable back to the same dict — the
        # canonical form + test equality prove the serialization
        # round-trips cleanly.
        assert json.loads(call["raw_body"]) == call["json_body"]
        # Delivery row should be terminal-success.
        delivery = db_session.scalars(
            select(WebhookDelivery).where(
                WebhookDelivery.subscription_id == sub.id,
                WebhookDelivery.event_id == event.id,
            )
        ).first()
        assert delivery is not None
        assert delivery.sent_at is not None
        assert delivery.last_status_code == 200
        assert delivery.attempt_count == 1

    def test_5xx_marks_transient(
        self,
        db_session: Session,
        admin_user,
    ) -> None:
        sub = _seed_sub(db_session, admin_user.id, patterns=["asset.*"])
        event = _seed_event(db_session, verb="asset.archived")
        poster = FakePoster(responses=[PostResult(status_code=503, error="service unavailable")])

        result = dispatch_recent_events(db_session, poster=poster)

        assert result.transient_failures == 1
        delivery = db_session.scalars(
            select(WebhookDelivery).where(
                WebhookDelivery.subscription_id == sub.id,
                WebhookDelivery.event_id == event.id,
            )
        ).first()
        assert delivery is not None
        assert delivery.sent_at is None  # retry on next tick
        assert delivery.last_status_code == 503
        assert delivery.attempt_count == 1

    def test_4xx_marks_terminal(
        self,
        db_session: Session,
        admin_user,
    ) -> None:
        sub = _seed_sub(db_session, admin_user.id, patterns=["asset.*"])
        event = _seed_event(db_session, verb="asset.archived")
        poster = FakePoster(responses=[PostResult(status_code=400, error="bad request body")])

        result = dispatch_recent_events(db_session, poster=poster)

        assert result.permanent_failures == 1
        delivery = db_session.scalars(
            select(WebhookDelivery).where(
                WebhookDelivery.subscription_id == sub.id,
                WebhookDelivery.event_id == event.id,
            )
        ).first()
        assert delivery is not None
        assert delivery.sent_at is not None  # terminal
        assert delivery.last_status_code == 400

    def test_408_429_are_retryable(
        self,
        db_session: Session,
        admin_user,
    ) -> None:
        # 408 Request Timeout + 429 Too Many Requests are 4xx
        # codes but SHOULD be retried. Dispatcher treats them as
        # transient.
        sub_a = _seed_sub(
            db_session,
            admin_user.id,
            patterns=["asset.*"],
            name="p-408",
            url="https://example.com/a",
        )
        sub_b = _seed_sub(
            db_session,
            admin_user.id,
            patterns=["asset.*"],
            name="p-429",
            url="https://example.com/b",
        )
        event = _seed_event(db_session, verb="asset.archived")
        poster = FakePoster(
            responses=[
                PostResult(status_code=408),
                PostResult(status_code=429),
            ]
        )
        result = dispatch_recent_events(db_session, poster=poster)
        assert result.transient_failures == 2
        assert result.permanent_failures == 0
        for sub in (sub_a, sub_b):
            delivery = db_session.scalars(
                select(WebhookDelivery).where(
                    WebhookDelivery.subscription_id == sub.id,
                    WebhookDelivery.event_id == event.id,
                )
            ).first()
            assert delivery is not None
            assert delivery.sent_at is None

    def test_large_retryable_error_is_bounded_for_delivery_row(
        self,
        db_session: Session,
        admin_user,
    ) -> None:
        sub = _seed_sub(db_session, admin_user.id, patterns=["asset.*"])
        event = _seed_event(db_session, verb="asset.archived")
        poster = FakePoster(
            responses=[
                PostResult(
                    status_code=429,
                    error="<html>" + ("rate limited" * 200),
                )
            ]
        )

        result = dispatch_recent_events(db_session, poster=poster)

        assert result.transient_failures == 1
        delivery = db_session.scalars(
            select(WebhookDelivery).where(
                WebhookDelivery.subscription_id == sub.id,
                WebhookDelivery.event_id == event.id,
            )
        ).first()
        assert delivery is not None
        assert delivery.sent_at is None
        assert delivery.last_status_code == 429
        assert delivery.last_error is not None
        assert len(delivery.last_error) == WEBHOOK_DELIVERY_LAST_ERROR_MAX_LENGTH

    def test_idempotent_on_overlap(
        self,
        db_session: Session,
        admin_user,
    ) -> None:
        # Running the dispatcher twice over the same event must
        # not produce a second delivery row (unique constraint
        # on (sub, event)). The second POST IS fired because
        # the first was transient (500) and the retry is expected.
        sub = _seed_sub(db_session, admin_user.id, patterns=["asset.*"])
        event = _seed_event(db_session, verb="asset.archived")
        poster = FakePoster(responses=[PostResult(status_code=503), PostResult(status_code=200)])
        dispatch_recent_events(db_session, poster=poster)
        dispatch_recent_events(db_session, poster=poster)
        # Exactly one row.
        rows = list(
            db_session.scalars(
                select(WebhookDelivery).where(
                    WebhookDelivery.subscription_id == sub.id,
                    WebhookDelivery.event_id == event.id,
                )
            ).all()
        )
        assert len(rows) == 1
        assert rows[0].attempt_count == 2
        assert rows[0].sent_at is not None  # second attempt succeeded
        assert rows[0].last_status_code == 200

    def test_terminal_row_not_refired(
        self,
        db_session: Session,
        admin_user,
    ) -> None:
        _seed_sub(db_session, admin_user.id, patterns=["asset.*"])
        _seed_event(db_session, verb="asset.archived")
        poster = FakePoster(responses=[PostResult(status_code=200)])
        dispatch_recent_events(db_session, poster=poster)
        calls_before = len(poster.calls)
        # Second tick — terminal row, no re-fire.
        dispatch_recent_events(db_session, poster=poster)
        assert len(poster.calls) == calls_before

    def test_disabled_sub_skipped(
        self,
        db_session: Session,
        admin_user,
    ) -> None:
        _seed_sub(
            db_session,
            admin_user.id,
            patterns=["asset.*"],
            enabled=False,
        )
        _seed_event(db_session, verb="asset.archived")
        poster = FakePoster(responses=[PostResult(status_code=200)])
        result = dispatch_recent_events(db_session, poster=poster)
        assert result.attempted == 0
        assert len(poster.calls) == 0

    def test_poisoned_after_max_attempts(
        self,
        db_session: Session,
        admin_user,
    ) -> None:
        sub = _seed_sub(db_session, admin_user.id, patterns=["asset.*"])
        event = _seed_event(db_session, verb="asset.archived")
        # Pre-seed the delivery row at MAX_SEND_ATTEMPTS so the
        # dispatcher treats it as poisoned on this tick.
        delivery = WebhookDelivery(
            subscription_id=sub.id,
            event_id=event.id,
            url=sub.url,
            attempt_count=MAX_SEND_ATTEMPTS,
        )
        db_session.add(delivery)
        db_session.commit()
        poster = FakePoster(responses=[PostResult(status_code=200)])
        result = dispatch_recent_events(db_session, poster=poster)
        assert result.poisoned == 1
        assert len(poster.calls) == 0

    def test_ssrf_at_send_time_stamps_terminal(
        self,
        db_session: Session,
        admin_user,
    ) -> None:
        # Register-time URL passed because it's a DNS name;
        # imagine DNS rebinding swapped it to a private IP by
        # send time. The dispatcher's send-time guard must
        # refuse + stamp the delivery terminal-error without
        # calling the poster.
        sub = _seed_sub(
            db_session,
            admin_user.id,
            patterns=["asset.*"],
            url="http://169.254.169.254/latest/",
            name="rebind-probe",
        )
        event = _seed_event(db_session, verb="asset.archived")
        poster = FakePoster()
        result = dispatch_recent_events(db_session, poster=poster)
        # Send-time guard prevented the POST entirely.
        assert len(poster.calls) == 0
        delivery = db_session.scalars(
            select(WebhookDelivery).where(
                WebhookDelivery.subscription_id == sub.id,
                WebhookDelivery.event_id == event.id,
            )
        ).first()
        assert delivery is not None
        assert delivery.sent_at is not None
        assert delivery.last_error is not None
        assert "private" in delivery.last_error
        assert result.permanent_failures == 1
