"""The Stripe client and the per-tenant customer it charges."""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import Any

import stripe
from sqlmodel import Session, select

from backend.config import settings
from backend.models.tenants.tenants import Tenant

logger = logging.getLogger(__name__)

#: How long the billing page waits for the card on file before showing none.
_CARD_READ_TIMEOUT_SECONDS = 5


class BillingNotConfigured(RuntimeError):
    """Stripe keys are not set for this deployment."""


class BillingError(ValueError):
    """A billing action cannot be taken in the tenant's current state."""


def stripe_enabled() -> bool:
    return bool(settings.stripe_secret_key)


def stripe_client(*, retries: int = 2, timeout_seconds: float | None = None) -> stripe.StripeClient:
    if not settings.stripe_secret_key:
        raise BillingNotConfigured("LODGE_STRIPE_SECRET_KEY is not set")
    if timeout_seconds is None:
        return stripe.StripeClient(settings.stripe_secret_key, max_network_retries=retries)
    return stripe.StripeClient(
        settings.stripe_secret_key,
        max_network_retries=retries,
        http_client=stripe.new_default_http_client(timeout=timeout_seconds),
    )


def ensure_customer(session: Session, tenant: Tenant) -> str:
    """The tenant's Stripe customer id, creating the customer once."""
    if tenant.stripe_customer_id:
        return tenant.stripe_customer_id
    customer = stripe_client().customers.create(
        params={
            "name": tenant.display_name or tenant.name,
            "metadata": {"lodge_tenant_id": str(tenant.id)},
        },
        options={"idempotency_key": f"lodge-customer-{tenant.id}"},
    )
    tenant.stripe_customer_id = customer.id
    session.add(tenant)
    session.flush()
    return customer.id


def as_dict(stripe_object: Any) -> dict[str, Any]:
    """A Stripe object as plain nested dicts (Stripe objects are not dicts)."""
    return stripe_object if isinstance(stripe_object, dict) else stripe_object.to_dict()


def card_fingerprint(payment_method: dict[str, Any]) -> str | None:
    """The card fingerprint of a payment method; None for a non-card method."""
    return (payment_method.get("card") or {}).get("fingerprint")


def attach_default_card(session: Session, tenant: Tenant, payment_method_id: str) -> str | None:
    """Make a saved card the customer's invoice default and record its fingerprint."""
    if not tenant.stripe_customer_id:
        raise BillingError("The tenant has no Stripe customer")
    client = stripe_client()
    method = as_dict(client.payment_methods.retrieve(payment_method_id))
    if method.get("customer") != tenant.stripe_customer_id:
        raise BillingError("The payment method belongs to a different customer")
    client.customers.update(
        tenant.stripe_customer_id,
        params={"invoice_settings": {"default_payment_method": payment_method_id}},
    )
    fingerprint = card_fingerprint(method)
    tenant.card_fingerprint = fingerprint
    session.add(tenant)
    session.flush()
    return fingerprint


def has_default_card(tenant: Tenant) -> bool:
    if not tenant.stripe_customer_id:
        return False
    customer = as_dict(stripe_client().customers.retrieve(tenant.stripe_customer_id))
    return bool((customer.get("invoice_settings") or {}).get("default_payment_method"))


def card_on_file(tenant: Tenant) -> dict[str, Any] | None:
    """Brand, last four digits and expiry of the customer's invoice default card.

    The billing page shows it beside the next charge. It is display only, so a
    Stripe failure is logged and answered with None rather than failing the page.
    """
    if not (stripe_enabled() and tenant.stripe_customer_id and tenant.card_fingerprint):
        return None
    # One expanded read on a short timeout with no retries: the default client
    # waits up to 80 seconds and retries twice, which would hold the whole page.
    client = stripe_client(retries=0, timeout_seconds=_CARD_READ_TIMEOUT_SECONDS)
    try:
        customer = as_dict(
            client.customers.retrieve(
                tenant.stripe_customer_id,
                params={"expand": ["invoice_settings.default_payment_method"]},
            )
        )
    except stripe.StripeError:
        logger.warning("Could not read the card on file for tenant %s", tenant.id, exc_info=True)
        return None
    method = (customer.get("invoice_settings") or {}).get("default_payment_method")
    card = (method.get("card") if isinstance(method, dict) else None) or {}
    if not card.get("last4"):
        return None
    return {
        "brand": card.get("brand"),
        "last4": card["last4"],
        "exp_month": card.get("exp_month"),
        "exp_year": card.get("exp_year"),
    }


def plan_discount(tenant: Tenant) -> dict[str, Any] | None:
    """The promotion applied to the plan's subscription, as the billing page shows it.

    Read from Stripe on each billing page load, like the card on file, so a
    code redeemed at Checkout or ended in Stripe shows at once. A discount
    whose coupon is limited to other products (a Growth-only code after a
    switch to Starter) does not apply to the plan and is left out. Display
    only: a Stripe failure is logged and answered with None.
    """
    if not (stripe_enabled() and tenant.stripe_subscription_id):
        return None
    client = stripe_client(retries=0, timeout_seconds=_CARD_READ_TIMEOUT_SECONDS)
    try:
        subscription = as_dict(
            client.subscriptions.retrieve(
                tenant.stripe_subscription_id,
                params={"expand": ["discounts.source.coupon"]},
            )
        )
    except stripe.StripeError:
        logger.warning("Could not read the plan discount for tenant %s", tenant.id, exc_info=True)
        return None
    items = (subscription.get("items") or {}).get("data") or []
    price = (items[0].get("price") or {}) if items else {}
    product = price.get("product")
    product_id = product.get("id") if isinstance(product, dict) else product
    for discount in subscription.get("discounts") or []:
        if not isinstance(discount, dict):
            continue
        coupon = (discount.get("source") or {}).get("coupon")
        # ``coupon.valid`` only says whether it can still be redeemed. A discount
        # already applied keeps running until its own ``end``.
        if not isinstance(coupon, dict):
            continue
        products = (coupon.get("applies_to") or {}).get("products") or []
        if products and product_id not in products:
            continue
        amount_off = coupon.get("amount_off")
        return {
            "name": coupon.get("name") or "Discount",
            "percent_off": coupon.get("percent_off"),
            "amount_off_usd": amount_off / 100 if amount_off else None,
            "ends_at": stripe_time(discount.get("end")),
        }
    return None


def portal_url(tenant: Tenant, *, return_url: str) -> str:
    """A Stripe customer portal session where the tenant updates its card."""
    if not tenant.stripe_customer_id:
        raise BillingError("No card is on file for this organization")
    portal = stripe_client().billing_portal.sessions.create(
        params={"customer": tenant.stripe_customer_id, "return_url": return_url}
    )
    return portal.url


def tenant_for_customer(session: Session, customer_id: str | None) -> Tenant | None:
    if not customer_id:
        return None
    return session.exec(
        select(Tenant).where(Tenant.stripe_customer_id == customer_id).with_for_update()
    ).first()


def stripe_time(value: Any) -> datetime | None:
    """A Stripe epoch-seconds timestamp as an aware UTC datetime; None when unset."""
    return datetime.fromtimestamp(int(value), tz=timezone.utc) if value else None


def tenant_id_from_metadata(metadata: dict[str, Any] | None) -> uuid.UUID | None:
    raw = (metadata or {}).get("lodge_tenant_id")
    try:
        return uuid.UUID(str(raw)) if raw else None
    except ValueError:
        return None
