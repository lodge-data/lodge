"""Synthetic webhook test delivery."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional

from sqlmodel import Session

from backend.modules.webhooks.dispatcher_security import _canonical_body, _send_url_is_safe, _sign
from backend.modules.webhooks.dispatcher_types import HttpPoster, HttpxPoster
from backend.modules.webhooks.service import decrypt_secret

TEST_DELIVERY_VERB = "webhook.test"


@dataclass(frozen=True)
class TestDeliveryResult:
    """Outcome of a one-shot synthetic delivery.

    ``status_code`` is ``None`` for transport-level failures (DNS /
    connect / timeout / SSRF refusal). ``error`` is a short
    diagnostic string mirroring :class:`PostResult`. ``signature``
    is the HMAC the test request was sent with — surfaced so the
    operator can verify their receiver's HMAC implementation
    matches without needing to capture the wire bytes themselves.
    """

    status_code: Optional[int]
    error: Optional[str]
    signature: str


def dispatch_test_delivery(
    session: Session,
    *,
    subscription_id: uuid.UUID,
    tenant_id: Optional[uuid.UUID] = None,
    poster: Optional[HttpPoster] = None,
    timeout_seconds: float = 10.0,
    now: Optional[datetime] = None,
) -> TestDeliveryResult:
    """Send a synthetic ``webhook.test`` POST to the subscription's
    URL using its current secret. Useful after rotation to confirm
    receivers updated correctly.

    NOT a delivery-history row — the synthetic payload is not a
    real event and tying it to ``WebhookDelivery`` would muddle
    the per-event uniqueness contract (no real event_id exists).
    The test outcome is returned to the caller for display.

    SSRF re-resolution runs same as a real delivery — a URL whose
    DNS now points at a private/loopback range fails with a clean
    error. Subscriptions that are ``enabled=False`` are STILL
    testable: the operator already opted in by hitting the
    explicit test endpoint, and rejecting disabled rows would
    block the natural "I just rotated, let me confirm before
    re-enabling" workflow.

    Raises :class:`backend.modules.webhooks.SubscriptionNotFoundError`
    when the subscription doesn't exist (matches the rest of the
    module's anti-enumeration posture).
    """
    from backend.modules.webhooks.service import (
        SubscriptionNotFoundError,
        get_subscription,
    )

    sub = get_subscription(session, subscription_id=subscription_id, tenant_id=tenant_id)
    if sub is None:
        # Defensive: ``get_subscription`` raises before reaching
        # here, but typing rules require the explicit guard.
        raise SubscriptionNotFoundError(f"webhook subscription {subscription_id} not found")

    # SSRF re-resolution runs BEFORE we decrypt the secret. Same
    # ordering as :func:`_attempt_send` (the production delivery
    # path) so an attacker-controlled URL that DNS-rebinds to a
    # private/loopback IP can't induce us to load the plaintext
    # secret into memory just to throw the request away. The
    # signature is omitted in this case — there's no valid
    # request bytes for the operator to verify against, and
    # returning a real HMAC for a request that was never sent
    # is misleading at best.
    if not _send_url_is_safe(sub.url):
        return TestDeliveryResult(
            status_code=None,
            error="url resolves to private/loopback/link-local",
            signature="",
        )

    current = now or datetime.now(timezone.utc)
    payload = {
        "event_id": str(uuid.uuid4()),
        "verb": TEST_DELIVERY_VERB,
        "actor_id": None,
        "project_id": None,
        "asset_kind": None,
        "asset_id": None,
        "emitted_at": current.isoformat(),
        # ``test=true`` lets receivers pattern-match on the body
        # in addition to the verb — defense-in-depth so a verb-
        # only filter that drops ``webhook.test`` still leaves
        # the body discriminator intact.
        "payload": {
            "test": True,
            "subscription_id": str(sub.id),
        },
    }
    canonical = _canonical_body(payload)
    plaintext_secret = decrypt_secret(sub.secret)
    signature = _sign(canonical, plaintext_secret)

    headers = {
        "Content-Type": "application/json",
        "User-Agent": "Lodge-Webhooks/1.0",
        "X-Lodge-Event-Id": str(payload["event_id"]),
        "X-Lodge-Timestamp": current.isoformat(),
        "X-Lodge-Signature": signature,
        # Receiver-friendly hint that this is a test ping. Optional
        # — receivers can ignore it; the verb already encodes the
        # same signal.
        "X-Lodge-Test": "1",
    }
    poster = poster or HttpxPoster()
    outcome = poster.post(
        sub.url,
        raw_body=canonical,
        json_body=payload,
        headers=headers,
        timeout_seconds=timeout_seconds,
    )
    return TestDeliveryResult(
        status_code=outcome.status_code,
        error=outcome.error,
        signature=signature,
    )


__all__ = ["TEST_DELIVERY_VERB", "TestDeliveryResult", "dispatch_test_delivery"]
