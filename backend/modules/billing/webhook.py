"""Verified, exactly-once handling of Stripe webhook events.

Nothing changes without a verified event: the payload is checked against the
``Stripe-Signature`` header and the webhook secret before it is parsed. Each
event id is recorded in ``stripe_events`` inside the same transaction as its
effects, so a replay is a no-op and a failed handler rolls back its record
too, letting Stripe deliver it again.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import stripe
from sqlalchemy.dialects.postgresql import insert
from sqlmodel import Session, col, select

from backend.config import settings
from backend.models.tenants.tenants import Tenant
from backend.models.usage.billing import StripeEvent
from backend.modules.billing.payments import apply_invoice, failed_stripe_invoices
from backend.modules.billing.plans import (
    SubscriptionView,
    handle_subscription_event,
    link_checkout_subscription,
    plan_for_price,
    plan_name,
    subscription_tenant,
)
from backend.modules.billing.stripe_api import (
    BillingError,
    BillingNotConfigured,
    as_dict,
    attach_default_card,
    card_fingerprint,
    has_default_card,
    stripe_client,
    tenant_for_customer,
    tenant_id_from_metadata,
)
from backend.modules.metering.alerts import notify_admins

logger = logging.getLogger(__name__)

TRIAL_ENDING_VERB = "tenant.billing.trial_ending"


class WebhookSignatureError(ValueError):
    """The payload is not a Stripe event signed with this deployment's secret."""


def verify_event(payload: bytes, signature: str | None) -> dict[str, Any]:
    """Return the event only when the signature matches the webhook secret."""
    if not settings.stripe_webhook_secret:
        raise BillingNotConfigured("LODGE_STRIPE_WEBHOOK_SECRET is not set")
    if not signature:
        raise WebhookSignatureError("Missing Stripe-Signature header")
    try:
        event = stripe.Webhook.construct_event(payload, signature, settings.stripe_webhook_secret)
    except (stripe.SignatureVerificationError, ValueError) as exc:
        raise WebhookSignatureError(str(exc)) from exc
    return as_dict(event)


@dataclass(frozen=True)
class CardSetup:
    """What a completed Checkout setup session saved."""

    checkout_session_id: str
    customer_id: str | None
    payment_method_id: str | None
    card_fingerprint: str | None
    tenant_id: uuid.UUID | None
    metadata: dict[str, Any]


def read_card_setup(checkout_session: dict[str, Any]) -> CardSetup:
    """The customer, card and fingerprint a setup-mode Checkout session saved."""
    payment_method_id = fingerprint = None
    setup_intent = checkout_session.get("setup_intent")
    if setup_intent:
        intent = as_dict(
            stripe_client().setup_intents.retrieve(
                setup_intent if isinstance(setup_intent, str) else setup_intent["id"],
                params={"expand": ["payment_method"]},
            )
        )
        method = intent.get("payment_method")
        if isinstance(method, dict):
            payment_method_id, fingerprint = method.get("id"), card_fingerprint(method)
        elif isinstance(method, str):
            payment_method_id = method
    metadata = checkout_session.get("metadata") or {}
    return CardSetup(
        checkout_session_id=checkout_session["id"],
        customer_id=checkout_session.get("customer"),
        payment_method_id=payment_method_id,
        card_fingerprint=fingerprint,
        tenant_id=_checkout_tenant_id(checkout_session),
        metadata=metadata,
    )


def _checkout_tenant_id(checkout_session: dict[str, Any]) -> uuid.UUID | None:
    """The tenant Lodge named on a Checkout session: its metadata, else its client reference."""
    return tenant_id_from_metadata(checkout_session.get("metadata")) or tenant_id_from_metadata(
        {"lodge_tenant_id": checkout_session.get("client_reference_id")}
    )


def _checkout_tenant(session: Session, tenant_id: uuid.UUID) -> Tenant | None:
    return session.exec(select(Tenant).where(Tenant.id == tenant_id).with_for_update()).first()


def handle_checkout_session_completed(
    session: Session, checkout_session: dict[str, Any]
) -> tuple[str, uuid.UUID | None]:
    """Save what a Checkout session collected: a card, or a plan subscription.

    A session names its tenant (``metadata.lodge_tenant_id`` or
    ``client_reference_id``, both set by Lodge on the server) and links that
    tenant's Stripe customer. In setup mode its card becomes the invoice
    default; in subscription mode (an upgrade from Free, or a plan started
    again after it ended) the plan subscription is adopted and mirrored, which
    puts the plan's preset in force.
    """
    mode = checkout_session.get("mode")
    if mode == "subscription":
        return _checkout_subscription(session, checkout_session)
    if mode != "setup":
        return "ignored_mode", None
    setup = read_card_setup(checkout_session)
    if setup.tenant_id is None:
        return "unknown_tenant", None
    tenant = _checkout_tenant(session, setup.tenant_id)
    if tenant is None:
        return "unknown_tenant", None
    if tenant.stripe_customer_id not in (None, setup.customer_id):
        raise BillingError("The Checkout session belongs to a different Stripe customer")
    tenant.stripe_customer_id = setup.customer_id
    session.add(tenant)
    session.flush()
    if setup.payment_method_id:
        attach_default_card(session, tenant, setup.payment_method_id)
    return "card_saved", tenant.id


def _checkout_subscription(
    session: Session, checkout_session: dict[str, Any]
) -> tuple[str, uuid.UUID | None]:
    tenant_id = _checkout_tenant_id(checkout_session)
    subscription = checkout_session.get("subscription")
    subscription_id = subscription.get("id") if isinstance(subscription, dict) else subscription
    if tenant_id is None:
        # Lodge names the organization on every Checkout it opens.
        return "unknown_tenant", None
    if not subscription_id:
        return "no_subscription", tenant_id
    tenant = _checkout_tenant(session, tenant_id)
    if tenant is None:
        return "unknown_tenant", None
    if tenant.stripe_subscription_id == subscription_id:
        return "already_linked", tenant.id
    link_checkout_subscription(
        session,
        tenant,
        customer_id=checkout_session.get("customer"),
        subscription_id=subscription_id,
    )
    return "subscription_linked", tenant.id


def handle_trial_will_end(
    session: Session, subscription: dict[str, Any]
) -> tuple[str, uuid.UUID | None]:
    """Stripe's three-day notice: tell the organization's administrators."""
    tenant, skipped = subscription_tenant(session, subscription)
    if tenant is None or skipped is not None:
        return skipped or "unknown_customer", tenant.id if tenant else None
    view = SubscriptionView.read(subscription)
    priced = plan_for_price(view.price_id)
    notify_admins(
        session,
        tenant_id=tenant.id,
        verb=TRIAL_ENDING_VERB,
        payload={
            "tenant_name": tenant.display_name or tenant.name,
            "trial_ends_on": view.trial_end.date().isoformat() if view.trial_end else None,
            "plan_name": plan_name(priced[0] if priced else tenant.plan),
        },
    )
    return "admins_notified", tenant.id


def _invoice_event(outcome: str) -> Callable[[Session, dict[str, Any]], tuple[str, Any]]:
    def handle(session: Session, invoice: dict[str, Any]) -> tuple[str, Any]:
        tenant = apply_invoice(session, invoice, outcome)  # type: ignore[arg-type]
        return ("applied", tenant.id) if tenant else ("not_lodge_invoice", None)

    return handle


def handle_payment_method_attached(
    session: Session, payment_method: dict[str, Any]
) -> tuple[str, uuid.UUID | None]:
    """Record a new card; make it the default when none is, and retry failed charges."""
    tenant = tenant_for_customer(session, payment_method.get("customer"))
    if tenant is None:
        return "unknown_customer", None
    failed = failed_stripe_invoices(session, tenant.id)
    if failed or not has_default_card(tenant):
        attach_default_card(session, tenant, payment_method["id"])
    else:
        tenant.card_fingerprint = card_fingerprint(payment_method) or tenant.card_fingerprint
        session.add(tenant)
    client = stripe_client()
    for stripe_invoice_id in failed:
        try:
            paid = as_dict(client.invoices.pay(stripe_invoice_id))
        except (stripe.CardError, stripe.InvalidRequestError) as exc:
            logger.warning("Retry of %s with the new card failed: %s", stripe_invoice_id, exc)
            continue
        apply_invoice(session, paid, "paid" if paid.get("status") == "paid" else "open")
    return "card_recorded", tenant.id


HANDLERS: dict[str, Callable[[Session, dict[str, Any]], tuple[str, Any]]] = {
    "checkout.session.completed": handle_checkout_session_completed,
    "customer.subscription.updated": handle_subscription_event,
    "customer.subscription.deleted": handle_subscription_event,
    "customer.subscription.trial_will_end": handle_trial_will_end,
    "invoice.paid": _invoice_event("paid"),
    "invoice.payment_failed": _invoice_event("payment_failed"),
    "invoice.marked_uncollectible": _invoice_event("uncollectible"),
    "invoice.voided": _invoice_event("void"),
    "payment_method.attached": handle_payment_method_attached,
}


def _handle(
    session: Session,
    event: dict[str, Any],
    handler: Callable[[Session, dict[str, Any]], tuple[str, Any]],
) -> tuple[str, Any]:
    """Run one handler; an event Lodge must never apply is recorded as rejected.

    A ``BillingError`` means the event contradicts what Lodge holds (another
    customer's card or subscription, a price that is no plan), so redelivery
    cannot fix it: its partial effects roll back to the savepoint and the
    rejection is logged and stored. Any other failure propagates, so Stripe
    redelivers.
    """
    try:
        with session.begin_nested():
            return handler(session, event["data"]["object"])
    except BillingError as exc:
        logger.error("Rejected Stripe event %s (%s): %s", event["id"], event["type"], exc)
        return "rejected", None


def process_event(session: Session, event: dict[str, Any]) -> str:
    """Apply one verified event exactly once; returns what happened.

    The caller commits. An exception leaves nothing recorded, so Stripe's
    retry applies the event again.
    """
    claimed = session.execute(
        insert(StripeEvent)
        .values(id=event["id"], type=event["type"], outcome="processing")
        .on_conflict_do_nothing(index_elements=["id"])
        .returning(col(StripeEvent.id))
    ).first()
    if claimed is None:
        return "duplicate"
    handler = HANDLERS.get(event["type"])
    outcome, tenant_id = _handle(session, event, handler) if handler else ("unhandled", None)
    row = session.exec(select(StripeEvent).where(StripeEvent.id == event["id"])).one()
    row.outcome = outcome
    row.tenant_id = tenant_id
    session.add(row)
    session.flush()
    logger.info("Stripe event %s (%s): %s", event["id"], event["type"], outcome)
    return outcome
