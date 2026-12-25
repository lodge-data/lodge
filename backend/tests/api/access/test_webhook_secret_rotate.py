"""Integration tests for ``POST /api/webhook-subscriptions/{id}/rotate-secret``."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.communications.webhook_subscriptions import WebhookSubscription
from backend.modules.webhooks.service import (
    decrypt_secret,
    rotate_secret,
)

pytestmark = pytest.mark.integration


_SECRET = "sentinel-sixteen-chars-for-tests-only"
_URL = "https://example.com/hook"


def _create(admin_client: TestClient, *, secret: str = _SECRET) -> dict:
    res = admin_client.post(
        "/api/webhook-subscriptions",
        json={
            "name": "rotate-probe",
            "url": _URL,
            "secret": secret,
            "event_patterns": ["asset.archived"],
            "enabled": True,
        },
    )
    assert res.status_code == 201, res.text
    return res.json()


# ---------------------------------------------------------------------------
# Service layer
# ---------------------------------------------------------------------------


class TestRotateSecretService:
    def test_returns_plaintext_and_swaps_ciphertext(
        self,
        admin_client: TestClient,
        db_session: Session,
    ) -> None:
        sub = _create(admin_client)
        sub_id = uuid.UUID(sub["id"])
        # Original encrypted form on disk.
        before = db_session.get(WebhookSubscription, sub_id)
        original_ciphertext = before.secret
        # Rotate via service. Caller owns commit.
        new_plaintext = rotate_secret(db_session, subscription_id=sub_id)
        db_session.commit()
        # Plaintext is the new secret.
        assert isinstance(new_plaintext, str)
        assert len(new_plaintext) > 16  # token_urlsafe(32) → ~43 chars
        # Encrypted form changed.
        after = db_session.get(WebhookSubscription, sub_id)
        assert after.secret != original_ciphertext
        # And decrypts to the new plaintext.
        assert decrypt_secret(after.secret) == new_plaintext

    def test_each_rotation_produces_unique_secret(
        self,
        admin_client: TestClient,
        db_session: Session,
    ) -> None:
        sub = _create(admin_client)
        sub_id = uuid.UUID(sub["id"])
        seen: set[str] = set()
        for _ in range(5):
            seen.add(rotate_secret(db_session, subscription_id=sub_id))
            db_session.commit()
        # 5 calls, 5 distinct CSPRNG outputs.
        assert len(seen) == 5

    def test_old_plaintext_no_longer_decrypts(
        self,
        admin_client: TestClient,
        db_session: Session,
    ) -> None:
        sub = _create(admin_client, secret="known-original-secret-value-x")
        sub_id = uuid.UUID(sub["id"])
        # Pre-rotation: known plaintext decrypts.
        before = db_session.get(WebhookSubscription, sub_id)
        assert decrypt_secret(before.secret) == "known-original-secret-value-x"
        rotate_secret(db_session, subscription_id=sub_id)
        db_session.commit()
        after = db_session.get(WebhookSubscription, sub_id)
        # The DB no longer holds the original plaintext under any
        # interpretation — decryption yields the new value, not
        # the old one.
        assert decrypt_secret(after.secret) != "known-original-secret-value-x"

    def test_missing_subscription_raises(self, db_session: Session) -> None:
        from backend.modules.webhooks import SubscriptionNotFoundError

        with pytest.raises(SubscriptionNotFoundError):
            rotate_secret(db_session, subscription_id=uuid.uuid4())

    def test_uses_for_update_lock(
        self,
        admin_client: TestClient,
        db_session: Session,
    ) -> None:
        # Regression guard: rotate_secret MUST acquire a row-level
        # lock so concurrent rotations serialize. We can't easily
        # prove the lock by spawning two real connections in a
        # single-session test, but we can assert the SQL it emits
        # contains FOR UPDATE — the exact mechanism that prevents
        # the orphaned-plaintext race.
        from sqlalchemy import event

        sub = _create(admin_client)
        sub_id = uuid.UUID(sub["id"])
        emitted: list[str] = []

        def _capture(conn, cursor, statement, parameters, context, executemany):
            emitted.append(statement)

        engine = db_session.get_bind()
        event.listen(engine, "before_cursor_execute", _capture)
        try:
            rotate_secret(db_session, subscription_id=sub_id)
            db_session.commit()
        finally:
            event.remove(engine, "before_cursor_execute", _capture)
        # At least one of the SQL statements emitted during the
        # rotation must include FOR UPDATE on webhook_subscriptions.
        # The exact statement shape varies across SQLAlchemy
        # versions but the keyword is stable.
        assert any("FOR UPDATE" in stmt and "webhook_subscriptions" in stmt for stmt in emitted), (
            f"rotate_secret must SELECT FOR UPDATE; emitted: {emitted}"
        )


# ---------------------------------------------------------------------------
# Endpoint
# ---------------------------------------------------------------------------


class TestRotateSecretEndpoint:
    def test_admin_rotation_returns_plaintext_once(
        self,
        admin_client: TestClient,
        db_session: Session,
    ) -> None:
        sub = _create(admin_client)
        res = admin_client.post(f"/api/webhook-subscriptions/{sub['id']}/rotate-secret")
        assert res.status_code == 200
        body = res.json()
        # Response carries ONLY the secret field — no metadata
        # leakage that would simplify rebuilding the row's other
        # state.
        assert set(body.keys()) == {"secret"}
        assert isinstance(body["secret"], str)
        assert len(body["secret"]) > 16

    def test_listing_does_not_resurrect_secret(
        self,
        admin_client: TestClient,
    ) -> None:
        sub = _create(admin_client)
        admin_client.post(f"/api/webhook-subscriptions/{sub['id']}/rotate-secret")
        # Re-listing must NOT include the secret. Rotation surfaces
        # plaintext exactly once; subsequent reads stay scrubbed.
        listing = admin_client.get("/api/webhook-subscriptions").json()
        for row in listing:
            assert "secret" not in row

    def test_rotation_persists_new_secret_for_delivery(
        self,
        admin_client: TestClient,
        db_session: Session,
    ) -> None:
        sub = _create(admin_client)
        res = admin_client.post(f"/api/webhook-subscriptions/{sub['id']}/rotate-secret")
        new_plaintext = res.json()["secret"]
        # The dispatcher path looks up the subscription + decrypts.
        # Verify the decrypt round-trip produces the same plaintext
        # the rotation endpoint just returned.
        row = db_session.get(WebhookSubscription, uuid.UUID(sub["id"]))
        from backend.modules.webhooks.service import decrypt_secret

        assert decrypt_secret(row.secret) == new_plaintext

    def test_unknown_subscription_404(
        self,
        admin_client: TestClient,
    ) -> None:
        res = admin_client.post(f"/api/webhook-subscriptions/{uuid.uuid4()}/rotate-secret")
        assert res.status_code == 404

    def test_consecutive_rotations_each_succeed(
        self,
        admin_client: TestClient,
    ) -> None:
        sub = _create(admin_client)
        seen: set[str] = set()
        for _ in range(3):
            res = admin_client.post(f"/api/webhook-subscriptions/{sub['id']}/rotate-secret")
            assert res.status_code == 200
            seen.add(res.json()["secret"])
        assert len(seen) == 3
