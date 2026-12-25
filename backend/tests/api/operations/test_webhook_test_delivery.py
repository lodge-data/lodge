"""Integration tests for ``POST /api/webhook-subscriptions/{id}/test``."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import uuid
from dataclasses import dataclass, field
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.modules.webhooks import (
    TEST_DELIVERY_VERB,
    PostResult,
    dispatch_test_delivery,
)
from backend.modules.webhooks.service import decrypt_secret

pytestmark = pytest.mark.integration


_SECRET = "sentinel-sixteen-chars-for-tests-only"
_URL = "https://example.com/hook"


def _create(admin_client: TestClient, *, secret: str = _SECRET) -> dict:
    res = admin_client.post(
        "/api/webhook-subscriptions",
        json={
            "name": "test-probe",
            "url": _URL,
            "secret": secret,
            "event_patterns": ["asset.archived"],
            "enabled": True,
        },
    )
    assert res.status_code == 201, res.text
    return res.json()


@dataclass
class FakePoster:
    """In-memory ``HttpPoster`` that records the call and returns
    a configurable :class:`PostResult`. Mirrors the test fixture
    used by the dispatcher tests."""

    status_code: int | None = 200
    error: str | None = None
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
                "timeout_seconds": timeout_seconds,
            }
        )
        return PostResult(status_code=self.status_code, error=self.error)


# ---------------------------------------------------------------------------
# Service layer
# ---------------------------------------------------------------------------


class TestDispatchTestDeliveryService:
    def test_success_returns_2xx_status(
        self,
        admin_client: TestClient,
        db_session: Session,
    ) -> None:
        sub = _create(admin_client)
        sub_id = uuid.UUID(sub["id"])
        poster = FakePoster(status_code=200)
        result = dispatch_test_delivery(db_session, subscription_id=sub_id, poster=poster)
        assert result.status_code == 200
        assert result.error is None
        # Exactly one call.
        assert len(poster.calls) == 1

    def test_payload_carries_test_verb(
        self,
        admin_client: TestClient,
        db_session: Session,
    ) -> None:
        sub = _create(admin_client)
        sub_id = uuid.UUID(sub["id"])
        poster = FakePoster(status_code=200)
        dispatch_test_delivery(db_session, subscription_id=sub_id, poster=poster)
        body = poster.calls[0]["json_body"]
        assert body["verb"] == TEST_DELIVERY_VERB
        assert body["payload"]["test"] is True
        assert body["payload"]["subscription_id"] == str(sub_id)

    def test_signature_matches_subscription_secret(
        self,
        admin_client: TestClient,
        db_session: Session,
    ) -> None:
        # The HMAC the dispatcher signs with MUST be over the same
        # bytes the receiver will compute its own HMAC over. Verify
        # the signature on the result decodes to the same digest a
        # receiver would produce locally.
        from backend.models.communications.webhook_subscriptions import WebhookSubscription

        sub = _create(admin_client)
        sub_id = uuid.UUID(sub["id"])
        poster = FakePoster(status_code=200)
        result = dispatch_test_delivery(db_session, subscription_id=sub_id, poster=poster)
        sub_row = db_session.get(WebhookSubscription, sub_id)
        plaintext_secret = decrypt_secret(sub_row.secret)
        raw_body = poster.calls[0]["raw_body"]
        expected_sig = base64.b64encode(
            hmac.new(plaintext_secret.encode("utf-8"), raw_body, hashlib.sha256).digest()
        ).decode("ascii")
        assert result.signature == expected_sig
        # The signature in the call's headers matches too.
        assert poster.calls[0]["headers"]["X-Lodge-Signature"] == expected_sig

    def test_4xx_returns_status_and_error(
        self,
        admin_client: TestClient,
        db_session: Session,
    ) -> None:
        sub = _create(admin_client)
        sub_id = uuid.UUID(sub["id"])
        poster = FakePoster(status_code=403, error="forbidden")
        result = dispatch_test_delivery(db_session, subscription_id=sub_id, poster=poster)
        assert result.status_code == 403
        assert result.error == "forbidden"

    def test_network_failure_returns_null_status(
        self,
        admin_client: TestClient,
        db_session: Session,
    ) -> None:
        sub = _create(admin_client)
        sub_id = uuid.UUID(sub["id"])
        poster = FakePoster(status_code=None, error="ConnectError")
        result = dispatch_test_delivery(db_session, subscription_id=sub_id, poster=poster)
        assert result.status_code is None
        assert result.error == "ConnectError"

    def test_disabled_subscription_still_testable(
        self,
        admin_client: TestClient,
        db_session: Session,
    ) -> None:
        # Disabled subs are explicitly opt-in for testing — the
        # operator hit the test endpoint, that's the consent.
        from backend.models.communications.webhook_subscriptions import WebhookSubscription

        sub = _create(admin_client)
        sub_id = uuid.UUID(sub["id"])
        sub_row = db_session.get(WebhookSubscription, sub_id)
        sub_row.enabled = False
        db_session.add(sub_row)
        db_session.commit()
        poster = FakePoster(status_code=200)
        result = dispatch_test_delivery(db_session, subscription_id=sub_id, poster=poster)
        assert result.status_code == 200

    def test_post_rotation_uses_new_secret(
        self,
        admin_client: TestClient,
        db_session: Session,
    ) -> None:
        # Real workflow: rotate the secret, then test the receiver.
        # The signature on the test call MUST match the post-rotation
        # secret, not the pre-rotation one.
        from backend.modules.webhooks import rotate_secret

        sub = _create(admin_client, secret="known-original-secret-value-x")
        sub_id = uuid.UUID(sub["id"])
        new_plaintext = rotate_secret(db_session, subscription_id=sub_id)
        db_session.commit()
        poster = FakePoster(status_code=200)
        result = dispatch_test_delivery(db_session, subscription_id=sub_id, poster=poster)
        # Receiver-side verification with the NEW secret matches.
        raw_body = poster.calls[0]["raw_body"]
        expected_sig = base64.b64encode(
            hmac.new(new_plaintext.encode("utf-8"), raw_body, hashlib.sha256).digest()
        ).decode("ascii")
        assert result.signature == expected_sig
        # The OLD secret would NOT match.
        old_sig = base64.b64encode(
            hmac.new(
                "known-original-secret-value-x".encode("utf-8"),
                raw_body,
                hashlib.sha256,
            ).digest()
        ).decode("ascii")
        assert result.signature != old_sig

    def test_missing_subscription_raises(self, db_session: Session) -> None:
        from backend.modules.webhooks import SubscriptionNotFoundError

        poster = FakePoster(status_code=200)
        with pytest.raises(SubscriptionNotFoundError):
            dispatch_test_delivery(db_session, subscription_id=uuid.uuid4(), poster=poster)

    def test_canonical_body_is_sorted_and_compact(
        self,
        admin_client: TestClient,
        db_session: Session,
    ) -> None:
        # Reproducibility: receivers verifying HMAC need the bytes
        # to match exactly. Sorted keys + ``,``/``:`` separators is
        # the canonical form. A regression here would break receiver-
        # side verification across deployments.
        sub = _create(admin_client)
        sub_id = uuid.UUID(sub["id"])
        poster = FakePoster(status_code=200)
        dispatch_test_delivery(db_session, subscription_id=sub_id, poster=poster)
        raw_body = poster.calls[0]["raw_body"]
        # Round-trip the bytes via json.loads + canonical re-dump and
        # confirm equality — proves the original was canonical.
        parsed = json.loads(raw_body)
        recanonical = json.dumps(parsed, sort_keys=True, separators=(",", ":")).encode("utf-8")
        assert raw_body == recanonical


# ---------------------------------------------------------------------------
# Endpoint
# ---------------------------------------------------------------------------


class TestEndpointTestDelivery:
    def test_admin_test_returns_status(
        self,
        admin_client: TestClient,
        app,
    ) -> None:
        # Override the FastAPI poster dependency so the endpoint
        # uses our fake — no real network call.
        from backend.api.webhook_subscriptions import _default_test_poster

        sub = _create(admin_client)
        poster = FakePoster(status_code=200)
        app.dependency_overrides[_default_test_poster] = lambda: poster
        try:
            res = admin_client.post(f"/api/webhook-subscriptions/{sub['id']}/test")
        finally:
            app.dependency_overrides.pop(_default_test_poster, None)
        assert res.status_code == 200
        body = res.json()
        assert body["status_code"] == 200
        assert body["error"] is None
        assert isinstance(body["signature"], str)
        assert len(body["signature"]) > 0

    def test_endpoint_propagates_4xx_status(
        self,
        admin_client: TestClient,
        app,
    ) -> None:
        from backend.api.webhook_subscriptions import _default_test_poster

        sub = _create(admin_client)
        poster = FakePoster(status_code=401, error="unauthorized")
        app.dependency_overrides[_default_test_poster] = lambda: poster
        try:
            res = admin_client.post(f"/api/webhook-subscriptions/{sub['id']}/test")
        finally:
            app.dependency_overrides.pop(_default_test_poster, None)
        # Endpoint always returns 200 — the upstream status lives in
        # the response body. Distinguishes "test executed" (200)
        # from "test couldn't run" (404 / etc.).
        assert res.status_code == 200
        assert res.json()["status_code"] == 401
        assert res.json()["error"] == "unauthorized"

    def test_unknown_subscription_404(
        self,
        admin_client: TestClient,
    ) -> None:
        res = admin_client.post(f"/api/webhook-subscriptions/{uuid.uuid4()}/test")
        assert res.status_code == 404

    def test_transport_failure_returns_502(
        self,
        admin_client: TestClient,
        app,
    ) -> None:
        # When the test couldn't reach the receiver at all
        # (transport failure or SSRF refusal), the endpoint MUST
        # discriminate on HTTP status — 502 lets a polling caller
        # distinguish "test ran" from "test couldn't run" without
        # parsing the error string.
        from backend.api.webhook_subscriptions import _default_test_poster

        sub = _create(admin_client)
        poster = FakePoster(status_code=None, error="ConnectError")
        app.dependency_overrides[_default_test_poster] = lambda: poster
        try:
            res = admin_client.post(f"/api/webhook-subscriptions/{sub['id']}/test")
        finally:
            app.dependency_overrides.pop(_default_test_poster, None)
        assert res.status_code == 502
        body = res.json()
        assert body["status_code"] is None
        assert body["error"] == "ConnectError"


class TestSSRFOrdering:
    def test_ssrf_refusal_omits_signature(
        self,
        admin_client: TestClient,
        db_session: Session,
    ) -> None:
        # SSRF refusal MUST NOT produce a real HMAC — the request
        # bytes were never assembled, so returning a "valid"
        # signature would be misleading. Also the secret should
        # not be decrypted at all on the SSRF path; this test
        # exercises the user-visible side of that ordering.
        from backend.models.communications.webhook_subscriptions import WebhookSubscription

        sub = _create(admin_client)
        sub_id = uuid.UUID(sub["id"])
        # Re-point the URL at a private IP so the SSRF guard fires.
        # Bypass create-time validation by editing the row directly.
        sub_row = db_session.get(WebhookSubscription, sub_id)
        sub_row.url = "http://10.0.0.1/hook"
        db_session.add(sub_row)
        db_session.commit()
        poster = FakePoster(status_code=200)
        result = dispatch_test_delivery(db_session, subscription_id=sub_id, poster=poster)
        assert result.status_code is None
        assert "private" in (result.error or "")
        # No signature: there are no request bytes for the operator
        # to verify against, so the field is empty rather than a
        # misleading "valid" HMAC.
        assert result.signature == ""
        # And critically: the poster was never called.
        assert poster.calls == []
