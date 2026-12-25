"""Stripe Checkout that starts a paid plan for an organization with none in force.

Used by ``POST /api/billing/self/upgrade`` (an administrator upgrading from
Free or from a Growth trial) and by signup when the person chose Starter or
Growth on the pricing page. The plan starts as soon as Checkout completes,
with no trial: the ``checkout.session.completed`` webhook links the
subscription (``plans.link_checkout_subscription``), which puts the plan's
preset in force and ends a running Growth trial.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit

from sqlmodel import Session

from backend.config import settings
from backend.models.tenants.tenants import Tenant
from backend.modules.billing.plans import INTERVALS, PLANS, price_for
from backend.modules.billing.stripe_api import (
    BillingError,
    BillingNotConfigured,
    as_dict,
    ensure_customer,
    stripe_client,
)
from backend.modules.metering.presets import PLAN_PRESETS

#: Where Stripe Checkout returns an administrator after an upgrade, or after leaving it.
UPGRADE_DONE_PATH = "/admin/billing-usage?upgrade=done"
UPGRADE_CANCEL_PATH = "/admin/billing-usage"


def start_plan_checkout(
    session: Session,
    tenant: Tenant,
    plan: str,
    interval: str,
    *,
    return_path: str | None = None,
    origin: str | None = None,
) -> str:
    """The Stripe Checkout page that starts ``plan`` billed every ``interval`` for ``tenant``.

    For a self-serve organization with no plan subscription in force: Free, a
    cardless Growth trial, or a paid plan that ended. Checkout is in
    subscription mode with no trial, and names the organization in
    ``client_reference_id`` and ``metadata.lodge_tenant_id``.

    Completing it returns the person to ``return_path`` (an app path such as
    the first chat) or, without one, to Billing & Usage with
    ``?upgrade=done``. Leaving it returns them to ``return_path`` or Billing &
    Usage, still on the plan they had. ``origin`` is the app's public origin
    and defaults to ``LODGE_FRONTEND_URL``.

    Any subscription Checkout the organization left open is expired first, so
    only one can ever complete. A subscription a completed Checkout already
    started, whose webhook has not linked it yet, refuses a second Checkout:
    the organization would otherwise pay for two plans. The caller holds the tenant row locked and
    commits, which keeps a newly created Stripe customer. Raises
    ``BillingError`` for a request that does not apply and
    ``BillingNotConfigured`` when Stripe, the plan's price or the app origin
    is missing.
    """
    if plan not in PLANS or interval not in INTERVALS:
        raise BillingError("Choose Starter or Growth, billed monthly or yearly")
    if tenant.marketplace is not None:
        raise BillingError("This organization's plan is billed by a marketplace. Change it there")
    if tenant.plan not in PLAN_PRESETS:
        raise BillingError(
            "This organization's plan is set by its contract. Contact us to change it"
        )
    if tenant.stripe_subscription_id and tenant.billing_state != "canceled":
        raise BillingError("This organization already has a plan. Change it in Billing & Usage")
    base = _app_origin(origin)
    success_path = _checked_return_path(return_path) if return_path else UPGRADE_DONE_PATH
    cancel_path = _checked_return_path(return_path) if return_path else UPGRADE_CANCEL_PATH
    price = price_for(plan, interval)
    customer_id = ensure_customer(session, tenant)
    client = stripe_client()
    expire_open_checkouts(client, customer_id)
    _refuse_unlinked_subscription(client, customer_id, tenant.stripe_subscription_id)
    metadata = {"lodge_tenant_id": str(tenant.id)}
    checkout = client.checkout.sessions.create(
        params={
            "mode": "subscription",
            "customer": customer_id,
            "client_reference_id": str(tenant.id),
            "line_items": [{"price": price, "quantity": 1}],
            "payment_method_collection": "always",
            # Lodge Builders and other promotion codes are entered on the Checkout page.
            "allow_promotion_codes": True,
            "subscription_data": {"metadata": metadata},
            "metadata": metadata,
            "success_url": f"{base}{success_path}",
            "cancel_url": f"{base}{cancel_path}",
        }
    )
    if not checkout.url:
        raise BillingError("Stripe Checkout returned no page to open")
    return str(checkout.url)


def _app_origin(origin: str | None) -> str:
    """The app's public origin with no trailing slash."""
    value = (origin or settings.frontend_url or "").strip().rstrip("/")
    parts = urlsplit(value)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise BillingNotConfigured("LODGE_FRONTEND_URL is not configured")
    return value


def _checked_return_path(path: str) -> str:
    """``path`` when it is a path inside the app, so Checkout can never send people elsewhere."""
    parts = urlsplit(path)
    if (
        not path.startswith("/")
        or path.startswith("//")
        or "\\" in path
        or parts.scheme
        or parts.netloc
        or any(ord(character) < 0x20 for character in path)
    ):
        raise BillingError("The return page must be a path inside Lodge")
    return path


def expire_open_checkouts(client: Any, customer_id: str) -> None:
    """Expire the customer's open subscription Checkouts so a second plan cannot start."""
    listed = as_dict(
        client.checkout.sessions.list(
            params={"customer": customer_id, "status": "open", "limit": 100}
        )
    )
    for checkout in listed.get("data") or []:
        if checkout.get("mode") == "subscription":
            client.checkout.sessions.expire(checkout["id"])


#: Stripe subscription statuses that still bill (or are about to).
LIVE_SUBSCRIPTION = frozenset({"active", "trialing", "past_due", "incomplete", "unpaid"})


def subscription_statuses(client: Any, customer_id: str) -> dict[str, str]:
    """Each of the Stripe customer's subscriptions (up to 100) by id, with its status."""
    listed = as_dict(
        client.subscriptions.list(params={"customer": customer_id, "status": "all", "limit": 100})
    )
    return {
        subscription["id"]: subscription.get("status") or ""
        for subscription in listed.get("data") or []
    }


def _refuse_unlinked_subscription(
    client: Any, customer_id: str, linked_subscription_id: str | None
) -> None:
    """Refuse when the customer has a live subscription Lodge has not linked yet."""
    for subscription_id, state in subscription_statuses(client, customer_id).items():
        if subscription_id != linked_subscription_id and state in LIVE_SUBSCRIPTION:
            raise BillingError(
                "A plan payment for this organization is still being confirmed. "
                "Refresh Billing & Usage in a minute"
            )


__all__ = [
    "LIVE_SUBSCRIPTION",
    "UPGRADE_CANCEL_PATH",
    "UPGRADE_DONE_PATH",
    "expire_open_checkouts",
    "start_plan_checkout",
    "subscription_statuses",
]
