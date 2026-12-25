"""An in-memory Stripe for billing tests.

It models only what Lodge calls: customers, payment methods, setup intents,
subscriptions, invoices and invoice items, and portal sessions. Objects come back as
``stripe.StripeObject`` so code reads them exactly as it reads the real SDK's
(attribute access and ``to_dict``). Install it with ``install_fake_stripe``.
"""

from __future__ import annotations

import hashlib
import hmac
import itertools
import time
from dataclasses import dataclass, field
from typing import Any

import stripe

WEBHOOK_SECRET = "whsec_test_lodge_billing"


def _obj(data: dict[str, Any]) -> stripe.StripeObject:
    return stripe.StripeObject.construct_from(data, "sk_test_fake")


@dataclass
class FakeStripe:
    customers_by_id: dict[str, dict[str, Any]] = field(default_factory=dict)
    payment_methods_by_id: dict[str, dict[str, Any]] = field(default_factory=dict)
    setup_intents_by_id: dict[str, dict[str, Any]] = field(default_factory=dict)
    invoices_by_id: dict[str, dict[str, Any]] = field(default_factory=dict)
    subscriptions_by_id: dict[str, dict[str, Any]] = field(default_factory=dict)
    discounts_by_id: dict[str, dict[str, Any]] = field(default_factory=dict)
    #: Every ``subscriptions.update`` call's params, in order.
    subscription_updates: list[dict[str, Any]] = field(default_factory=list)
    #: When set, ``subscriptions.update`` raises it instead of applying the change.
    update_error: Exception | None = None
    items: list[dict[str, Any]] = field(default_factory=list)
    idempotency: dict[str, str] = field(default_factory=dict)
    #: When set, ``invoices.pay`` declines with this decline code.
    decline: str | None = None
    calls: list[str] = field(default_factory=list)
    _ids: itertools.count = field(default_factory=itertools.count)

    def next_id(self, prefix: str) -> str:
        return f"{prefix}_{next(self._ids)}"

    # Service namespaces, matching ``StripeClient``.
    @property
    def customers(self) -> "FakeStripe._Customers":
        return FakeStripe._Customers(self)

    @property
    def payment_methods(self) -> "FakeStripe._PaymentMethods":
        return FakeStripe._PaymentMethods(self)

    @property
    def setup_intents(self) -> "FakeStripe._SetupIntents":
        return FakeStripe._SetupIntents(self)

    @property
    def subscriptions(self) -> "FakeStripe._Subscriptions":
        return FakeStripe._Subscriptions(self)

    @property
    def invoices(self) -> "FakeStripe._Invoices":
        return FakeStripe._Invoices(self)

    @property
    def invoice_items(self) -> "FakeStripe._InvoiceItems":
        return FakeStripe._InvoiceItems(self)

    @property
    def billing_portal(self) -> Any:
        fake = self

        class _Sessions:
            def create(self, params: dict[str, Any]) -> stripe.StripeObject:
                fake.calls.append("portal.create")
                return _obj(
                    {
                        "id": fake.next_id("bps"),
                        "url": f"https://billing.stripe.test/{params['customer']}",
                        "return_url": params["return_url"],
                    }
                )

        class _Portal:
            sessions = _Sessions()

        return _Portal()

    # Test setup helpers.
    def add_customer(self, *, default_payment_method: str | None = None) -> str:
        customer_id = self.next_id("cus")
        self.customers_by_id[customer_id] = {
            "id": customer_id,
            "invoice_settings": {"default_payment_method": default_payment_method},
        }
        return customer_id

    def add_card(self, customer_id: str, fingerprint: str = "fp_test") -> str:
        method_id = self.next_id("pm")
        self.payment_methods_by_id[method_id] = {
            "id": method_id,
            "customer": customer_id,
            "card": {
                "fingerprint": fingerprint,
                "brand": "visa",
                "last4": "4242",
                "exp_month": 12,
                "exp_year": 2030,
            },
        }
        return method_id

    def add_setup_intent(self, method_id: str) -> str:
        intent_id = self.next_id("seti")
        self.setup_intents_by_id[intent_id] = {"id": intent_id, "payment_method": method_id}
        return intent_id

    def add_subscription(
        self,
        customer_id: str,
        price_id: str,
        *,
        status: str = "active",
        trial_end: int | None = None,
        period_end: int | None = None,
        default_payment_method: str | None = None,
    ) -> str:
        """A subscription with one price; the period end sits on its item, as in Stripe."""
        subscription_id = self.next_id("sub")
        self.subscriptions_by_id[subscription_id] = {
            "id": subscription_id,
            "object": "subscription",
            "customer": customer_id,
            "status": status,
            "trial_end": trial_end,
            "cancel_at_period_end": False,
            "ended_at": None,
            "default_payment_method": default_payment_method,
            "items": {
                "object": "list",
                "data": [
                    {
                        "id": self.next_id("si"),
                        "price": {"id": price_id},
                        "current_period_end": period_end or int(time.time()) + 30 * 86_400,
                    }
                ],
            },
        }
        return subscription_id

    def add_discount(
        self,
        subscription_id: str,
        *,
        name: str = "Lodge Builders",
        percent_off: float | None = 100,
        amount_off_cents: int | None = None,
        end: int | None = None,
        products: list[str] | None = None,
    ) -> str:
        """A promotion code redeemed on the subscription, as Checkout records it."""
        discount_id = self.next_id("di")
        coupon: dict[str, Any] = {
            "id": self.next_id("co"),
            "object": "coupon",
            "name": name,
            "percent_off": percent_off,
            "amount_off": amount_off_cents,
            "valid": True,
        }
        if products is not None:
            coupon["applies_to"] = {"products": products}
        self.discounts_by_id[discount_id] = {
            "id": discount_id,
            "object": "discount",
            "end": end,
            "source": {"type": "coupon", "coupon": coupon},
        }
        self.subscriptions_by_id[subscription_id].setdefault("discounts", []).append(discount_id)
        return discount_id

    class _Subscriptions:
        def __init__(self, fake: "FakeStripe"):
            self.fake = fake

        def retrieve(
            self, subscription_id: str, params: dict[str, Any] | None = None
        ) -> stripe.StripeObject:
            subscription = dict(self.fake.subscriptions_by_id[subscription_id])
            method = subscription.get("default_payment_method")
            expand = (params or {}).get("expand", [])
            if method and "default_payment_method" in expand:
                subscription["default_payment_method"] = self.fake.payment_methods_by_id[method]
            if "discounts.source.coupon" in expand:
                subscription["discounts"] = [
                    self.fake.discounts_by_id[d] for d in subscription.get("discounts", [])
                ]
            return _obj(subscription)

        def update(self, subscription_id: str, params: dict[str, Any]) -> stripe.StripeObject:
            self.fake.calls.append("subscriptions.update")
            self.fake.subscription_updates.append(params)
            if self.fake.update_error is not None:
                raise self.fake.update_error
            subscription = self.fake.subscriptions_by_id[subscription_id]
            for change in params.get("items", []):
                item = next(i for i in subscription["items"]["data"] if i["id"] == change["id"])
                item["price"] = {"id": change["price"]}
            if params.get("trial_end") == "now":
                subscription["trial_end"] = int(time.time())
                subscription["status"] = "active"
            if "cancel_at_period_end" in params:
                subscription["cancel_at_period_end"] = params["cancel_at_period_end"]
            return _obj(subscription)

    class _Customers:
        def __init__(self, fake: "FakeStripe"):
            self.fake = fake

        def create(self, params: dict[str, Any], options: dict[str, Any]) -> stripe.StripeObject:
            key = options["idempotency_key"]
            if key not in self.fake.idempotency:
                customer_id = self.fake.add_customer()
                self.fake.customers_by_id[customer_id]["metadata"] = params.get("metadata", {})
                self.fake.idempotency[key] = customer_id
            return _obj(self.fake.customers_by_id[self.fake.idempotency[key]])

        def retrieve(
            self, customer_id: str, params: dict[str, Any] | None = None
        ) -> stripe.StripeObject:
            customer = self.fake.customers_by_id[customer_id]
            expand = (params or {}).get("expand", [])
            method_id = customer["invoice_settings"].get("default_payment_method")
            if "invoice_settings.default_payment_method" in expand and method_id:
                customer = {
                    **customer,
                    "invoice_settings": {
                        **customer["invoice_settings"],
                        "default_payment_method": self.fake.payment_methods_by_id[method_id],
                    },
                }
            return _obj(customer)

        def update(self, customer_id: str, params: dict[str, Any]) -> stripe.StripeObject:
            self.fake.calls.append("customers.update")
            customer = self.fake.customers_by_id[customer_id]
            customer["invoice_settings"].update(params.get("invoice_settings", {}))
            return _obj(customer)

    class _PaymentMethods:
        def __init__(self, fake: "FakeStripe"):
            self.fake = fake

        def retrieve(self, method_id: str) -> stripe.StripeObject:
            return _obj(self.fake.payment_methods_by_id[method_id])

    class _SetupIntents:
        def __init__(self, fake: "FakeStripe"):
            self.fake = fake

        def retrieve(self, intent_id: str, params: dict[str, Any]) -> stripe.StripeObject:
            intent = dict(self.fake.setup_intents_by_id[intent_id])
            if "payment_method" in params.get("expand", []):
                intent["payment_method"] = self.fake.payment_methods_by_id[intent["payment_method"]]
            return _obj(intent)

    class _Invoices:
        def __init__(self, fake: "FakeStripe"):
            self.fake = fake

        def create(self, params: dict[str, Any], options: dict[str, Any]) -> stripe.StripeObject:
            self.fake.calls.append("invoices.create")
            key = options["idempotency_key"]
            if key not in self.fake.idempotency:
                invoice_id = self.fake.next_id("in")
                self.fake.invoices_by_id[invoice_id] = {
                    "id": invoice_id,
                    "object": "invoice",
                    "customer": params["customer"],
                    "status": "draft",
                    "attempt_count": 0,
                    "amount_due": 0,
                    "metadata": params.get("metadata", {}),
                    "hosted_invoice_url": None,
                    "status_transitions": {"paid_at": None},
                }
                self.fake.idempotency[key] = invoice_id
            return _obj(self.fake.invoices_by_id[self.fake.idempotency[key]])

        def retrieve(self, invoice_id: str) -> stripe.StripeObject:
            return _obj(self.fake.invoices_by_id[invoice_id])

        def finalize_invoice(self, invoice_id: str, params: dict[str, Any]) -> stripe.StripeObject:
            self.fake.calls.append("invoices.finalize")
            invoice = self.fake.invoices_by_id[invoice_id]
            invoice["status"] = "open"
            invoice["hosted_invoice_url"] = f"https://invoice.stripe.test/{invoice_id}"
            invoice["amount_due"] = sum(
                item["amount"] for item in self.fake.items if item["invoice"] == invoice_id
            )
            return _obj(invoice)

        def pay(self, invoice_id: str) -> stripe.StripeObject:
            self.fake.calls.append("invoices.pay")
            invoice = self.fake.invoices_by_id[invoice_id]
            invoice["attempt_count"] += 1
            if self.fake.decline:
                raise stripe.CardError(
                    "Your card was declined.", None, self.fake.decline, http_status=402
                )
            invoice["status"] = "paid"
            invoice["status_transitions"] = {"paid_at": int(time.time())}
            return _obj(invoice)

    class _InvoiceItems:
        def __init__(self, fake: "FakeStripe"):
            self.fake = fake

        def create(self, params: dict[str, Any], options: dict[str, Any]) -> stripe.StripeObject:
            key = options["idempotency_key"]
            if key not in self.fake.idempotency:
                item = {"id": self.fake.next_id("ii"), **params}
                self.fake.items.append(item)
                self.fake.idempotency[key] = item["id"]
            return _obj(next(i for i in self.fake.items if i["id"] == self.fake.idempotency[key]))

        def list(self, params: dict[str, Any]) -> stripe.StripeObject:
            data = [item for item in self.fake.items if item["invoice"] == params["invoice"]]
            return _obj({"object": "list", "data": data, "has_more": False})


PRICES = {
    ("starter", "month"): "price_starter_month",
    ("starter", "year"): "price_starter_year",
    ("growth", "month"): "price_growth_month",
    ("growth", "year"): "price_growth_year",
}


def install_fake_stripe(monkeypatch: Any) -> FakeStripe:
    """Route every ``stripe_client()`` to a fresh fake, set both secrets and the plan prices."""
    from backend.config import settings

    fake = FakeStripe()
    monkeypatch.setattr(settings, "stripe_secret_key", "sk_test_fake")
    monkeypatch.setattr(settings, "stripe_webhook_secret", WEBHOOK_SECRET)
    for (plan, interval), price in PRICES.items():
        monkeypatch.setattr(settings, f"stripe_price_{plan}_{interval}", price)
    monkeypatch.setattr(stripe, "StripeClient", lambda *_args, **_kwargs: fake)
    return fake


def signed_headers(payload: bytes, secret: str = WEBHOOK_SECRET) -> dict[str, str]:
    """A ``Stripe-Signature`` header computed the way Stripe signs deliveries."""
    timestamp = int(time.time())
    signature = hmac.new(
        secret.encode(), f"{timestamp}.".encode() + payload, hashlib.sha256
    ).hexdigest()
    return {"stripe-signature": f"t={timestamp},v1={signature}"}
