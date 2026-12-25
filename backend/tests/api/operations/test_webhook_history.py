"""Integration tests for webhook delivery history + force-retry."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.communications.webhook_deliveries import WebhookDelivery
from backend.models.communications.webhook_subscriptions import WebhookSubscription
from backend.models.events.domain_events import DomainEvent
from backend.modules.webhooks.dispatcher import MAX_SEND_ATTEMPTS
from backend.modules.webhooks.service import encrypt_secret

pytestmark = pytest.mark.integration


_SECRET = "sentinel-sixteen-chars-at-minimum"


def _seed_sub(db_session: Session, user_id: uuid.UUID) -> WebhookSubscription:
    row = WebhookSubscription(
        user_id=user_id,
        name="hist-probe",
        url="https://example.com/hook",
        secret=encrypt_secret(_SECRET),
        event_patterns=["asset.*"],
        enabled=True,
    )
    db_session.add(row)
    db_session.commit()
    db_session.refresh(row)
    return row


def _seed_event(db_session: Session) -> DomainEvent:
    row = DomainEvent(
        verb="asset.archived",
        payload={},
        emitted_at=datetime.now(timezone.utc),
    )
    db_session.add(row)
    db_session.commit()
    db_session.refresh(row)
    return row


def _seed_delivery(
    db_session: Session,
    sub_id: uuid.UUID,
    event_id: uuid.UUID,
    *,
    status_code: int | None = 200,
    sent: bool = True,
    attempts: int = 1,
    error: str | None = None,
) -> WebhookDelivery:
    row = WebhookDelivery(
        subscription_id=sub_id,
        event_id=event_id,
        url="https://example.com/hook",
        attempt_count=attempts,
        last_status_code=status_code,
        last_error=error,
        sent_at=datetime.now(timezone.utc) if sent else None,
    )
    db_session.add(row)
    db_session.commit()
    db_session.refresh(row)
    return row


class TestListDeliveries:
    def test_returns_newest_first(
        self,
        admin_client: TestClient,
        db_session: Session,
        admin_user,
    ) -> None:
        sub = _seed_sub(db_session, admin_user.id)
        event_a = _seed_event(db_session)
        event_b = _seed_event(db_session)
        _seed_delivery(db_session, sub.id, event_a.id, status_code=200)
        _seed_delivery(db_session, sub.id, event_b.id, status_code=503, sent=False)

        res = admin_client.get(f"/api/webhook-subscriptions/{sub.id}/deliveries")
        assert res.status_code == 200, res.text
        body = res.json()
        assert len(body) == 2
        # Newest-first → event_b (503 pending) before event_a (200 sent).
        assert body[0]["status"] == "pending"
        assert body[1]["status"] == "sent"

    def test_status_labels(
        self,
        admin_client: TestClient,
        db_session: Session,
        admin_user,
    ) -> None:
        sub = _seed_sub(db_session, admin_user.id)
        # 2xx → sent
        _seed_delivery(db_session, sub.id, _seed_event(db_session).id, status_code=200)
        # 4xx → failed
        _seed_delivery(db_session, sub.id, _seed_event(db_session).id, status_code=400)
        # attempt cap → poisoned
        _seed_delivery(
            db_session,
            sub.id,
            _seed_event(db_session).id,
            status_code=503,
            sent=False,
            attempts=MAX_SEND_ATTEMPTS,
        )
        # retry window → pending
        _seed_delivery(
            db_session,
            sub.id,
            _seed_event(db_session).id,
            status_code=503,
            sent=False,
            attempts=2,
        )

        body = admin_client.get(f"/api/webhook-subscriptions/{sub.id}/deliveries").json()
        statuses = {row["status"] for row in body}
        assert statuses == {"sent", "failed", "poisoned", "pending"}

    def test_missing_sub_is_404(self, admin_client: TestClient) -> None:
        res = admin_client.get(f"/api/webhook-subscriptions/{uuid.uuid4()}/deliveries")
        assert res.status_code == 404

    def test_non_admin_rejected(self, user_client: TestClient) -> None:
        # Even a valid sub id — non-admin can't list.
        res = user_client.get(f"/api/webhook-subscriptions/{uuid.uuid4()}/deliveries")
        assert res.status_code in (401, 403)

    def test_limit_bounds(
        self,
        admin_client: TestClient,
        db_session: Session,
        admin_user,
    ) -> None:
        sub = _seed_sub(db_session, admin_user.id)
        # Pydantic's ge/le caps enforce 1..500; outside the band → 422.
        res = admin_client.get(f"/api/webhook-subscriptions/{sub.id}/deliveries?limit=0")
        assert res.status_code == 422
        res = admin_client.get(f"/api/webhook-subscriptions/{sub.id}/deliveries?limit=501")
        assert res.status_code == 422


class TestRetry:
    def test_resets_terminal_row(
        self,
        admin_client: TestClient,
        db_session: Session,
        admin_user,
    ) -> None:
        sub = _seed_sub(db_session, admin_user.id)
        event = _seed_event(db_session)
        delivery = _seed_delivery(
            db_session,
            sub.id,
            event.id,
            status_code=400,
            attempts=3,
            error="receiver rejected",
        )
        assert delivery.sent_at is not None
        res = admin_client.post(f"/api/webhook-deliveries/{delivery.id}/retry")
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["status"] == "pending"
        assert body["sent_at"] is None
        assert body["attempt_count"] == 0
        assert body["last_error"] is None
        # ``last_status_code`` preserved — admin UI can still show
        # the previous outcome until the next attempt lands.
        assert body["last_status_code"] == 400

    def test_resets_poisoned_row(
        self,
        admin_client: TestClient,
        db_session: Session,
        admin_user,
    ) -> None:
        sub = _seed_sub(db_session, admin_user.id)
        event = _seed_event(db_session)
        delivery = _seed_delivery(
            db_session,
            sub.id,
            event.id,
            status_code=503,
            sent=False,
            attempts=MAX_SEND_ATTEMPTS,
        )
        res = admin_client.post(f"/api/webhook-deliveries/{delivery.id}/retry")
        assert res.status_code == 200
        assert res.json()["attempt_count"] == 0
        assert res.json()["status"] == "pending"

    def test_missing_404(self, admin_client: TestClient) -> None:
        res = admin_client.post(f"/api/webhook-deliveries/{uuid.uuid4()}/retry")
        assert res.status_code == 404

    def test_orphaned_delivery_404(
        self,
        admin_client: TestClient,
        db_session: Session,
    ) -> None:
        # SET NULL cascade: a delivery whose parent
        # sub was deleted has subscription_id = NULL. Retry must
        # 404 rather than re-fire against a stale URL.
        row = WebhookDelivery(
            subscription_id=None,
            event_id=None,
            url="https://example.com/orphan",
            attempt_count=1,
            last_status_code=400,
            sent_at=datetime.now(timezone.utc),
        )
        db_session.add(row)
        db_session.commit()
        db_session.refresh(row)
        res = admin_client.post(f"/api/webhook-deliveries/{row.id}/retry")
        assert res.status_code == 404

    def test_non_admin_rejected(self, user_client: TestClient) -> None:
        res = user_client.post(f"/api/webhook-deliveries/{uuid.uuid4()}/retry")
        assert res.status_code in (401, 403)
