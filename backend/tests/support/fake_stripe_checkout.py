"""Stripe Checkout (subscription mode) on top of the in-memory billing fake.

``install_fake_stripe_checkout`` returns a fake that also creates, retrieves
and expires hosted Checkout sessions, cancels subscriptions, and can complete
a session the way a customer would: a card is saved to the session's
customer, the plan subscription starts (trialing when the session asked for
a trial) and a ``checkout.session.completed`` payload is produced for the
webhook.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

import stripe

from backend.tests.support.fake_stripe import FakeStripe, _obj


@dataclass
class FakeStripeCheckout(FakeStripe):
    checkout_sessions_by_id: dict[str, dict[str, Any]] = field(default_factory=dict)
    canceled_subscriptions: list[str] = field(default_factory=list)

    @property
    def checkout(self) -> Any:
        fake = self

        class _Sessions:
            def create(self, params: dict[str, Any]) -> stripe.StripeObject:
                fake.calls.append("checkout.sessions.create")
                if "payment_method_types" in params:
                    # Stripe's current API rejects it; methods come from the
                    # account's payment method configuration instead.
                    raise stripe.InvalidRequestError(
                        "The `payment_method_types` parameter is no longer supported", None
                    )
                session_id = fake.next_id("cs_test")
                fake.checkout_sessions_by_id[session_id] = {
                    "id": session_id,
                    "object": "checkout.session",
                    "url": f"https://checkout.stripe.com/c/pay/{session_id}",
                    "status": "open",
                    "subscription": None,
                    **params,
                }
                return _obj(fake.checkout_sessions_by_id[session_id])

            def retrieve(self, session_id: str) -> stripe.StripeObject:
                return _obj(fake.checkout_sessions_by_id[session_id])

            def list(self, params: dict[str, Any]) -> stripe.StripeObject:
                data = [
                    checkout
                    for checkout in fake.checkout_sessions_by_id.values()
                    if checkout.get("customer") == params.get("customer")
                    and ("status" not in params or checkout["status"] == params["status"])
                ]
                return _obj({"object": "list", "data": data, "has_more": False})

            def expire(self, session_id: str) -> stripe.StripeObject:
                fake.calls.append("checkout.sessions.expire")
                checkout = fake.checkout_sessions_by_id[session_id]
                if checkout["status"] != "open":
                    raise stripe.InvalidRequestError("Only open sessions can be expired", None)
                checkout["status"] = "expired"
                return _obj(checkout)

        class _Checkout:
            sessions = _Sessions()

        return _Checkout()

    @property
    def subscriptions(self) -> Any:
        fake = self
        base = FakeStripe._Subscriptions(self)

        class _Subscriptions:
            retrieve = base.retrieve
            update = base.update

            def list(self, params: dict[str, Any]) -> stripe.StripeObject:
                data = [
                    subscription
                    for subscription in fake.subscriptions_by_id.values()
                    if subscription.get("customer") == params.get("customer")
                    and params.get("status", "all") in ("all", subscription["status"])
                ]
                return _obj({"object": "list", "data": data, "has_more": False})

            def cancel(self, subscription_id: str) -> stripe.StripeObject:
                fake.calls.append("subscriptions.cancel")
                subscription = fake.subscriptions_by_id[subscription_id]
                if subscription["status"] == "canceled":
                    raise stripe.InvalidRequestError("Subscription is already canceled", None)
                subscription["status"] = "canceled"
                subscription["ended_at"] = int(time.time())
                fake.canceled_subscriptions.append(subscription_id)
                return _obj(subscription)

        return _Subscriptions()

    def complete_checkout(self, session_id: str, *, fingerprint: str) -> dict[str, Any]:
        """Save a card and start the plan subscription; returns the completed session."""
        checkout = self.checkout_sessions_by_id[session_id]
        if checkout["status"] != "open":
            raise AssertionError(f"Checkout {session_id} is {checkout['status']}, not open")
        method_id = self.add_card(checkout["customer"], fingerprint=fingerprint)
        trial_days = (checkout.get("subscription_data") or {}).get("trial_period_days")
        subscription_id = self.add_subscription(
            checkout["customer"],
            checkout["line_items"][0]["price"],
            status="trialing" if trial_days else "active",
            trial_end=int(time.time()) + trial_days * 86_400 if trial_days else None,
            default_payment_method=method_id,
        )
        checkout["status"] = "complete"
        checkout["subscription"] = subscription_id
        return {
            "id": session_id,
            "object": "checkout.session",
            "mode": checkout["mode"],
            "customer": checkout["customer"],
            "subscription": subscription_id,
            "metadata": dict(checkout["metadata"]),
            "client_reference_id": checkout.get("client_reference_id"),
        }


def install_fake_stripe_checkout(monkeypatch: Any) -> FakeStripeCheckout:
    """Route every ``stripe_client()`` to a fresh Checkout-capable fake with plan prices."""
    from backend.config import settings
    from backend.tests.support.fake_stripe import PRICES, WEBHOOK_SECRET

    fake = FakeStripeCheckout()
    monkeypatch.setattr(settings, "stripe_secret_key", "sk_test_fake")
    monkeypatch.setattr(settings, "stripe_webhook_secret", WEBHOOK_SECRET)
    for (plan, interval), price in PRICES.items():
        monkeypatch.setattr(settings, f"stripe_price_{plan}_{interval}", price)
    monkeypatch.setattr(stripe, "StripeClient", lambda *_args, **_kwargs: fake)
    return fake
