"""End an organization's billing before its administrator deletes it.

A Stripe-billed organization's open subscription Checkouts are expired, so
none can start a plan after the organization is gone, and every subscription
on its customer that still bills is canceled at once, with no proration and
no Stripe final invoice: Lodge bills the usage itself, below. The Stripe
customer and its past invoices stay in Stripe for accounting.

A Microsoft-billed organization pays Microsoft, and Lodge cannot cancel a
Microsoft subscription for it. Deletion waits until Microsoft reports the
subscription ended, which is the same check retention deletion makes.

The usage a Stripe-billed organization owes is frozen in the deletion's
transaction (``freeze_final_usage``): last month if it was not closed yet,
and this month up to the moment of deletion, as finalized invoices, recorded
in the deletion's audit event. The purge then charges them, plus any amount
carried from earlier months, on one Stripe invoice to the default card
(``charge_final_usage``), and audits the outcome. Charging only after the
deletion commits means a deletion that rolls back has charged nothing, and
the frozen invoices' ids key Stripe's idempotency, so a retried purge never
charges twice. A declined charge does not stop the purge; the open invoice
stays on the Stripe customer, where Stripe keeps retrying it. Stripe being
unreachable fails the purge run instead, which retries a minute later, so an
outage never deletes usage that was not billed.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import stripe
from sqlmodel import Session, col, select

from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ops.audit_log import record_event
from backend.core.utils.datetime import to_aware_utc
from backend.models.tenants.tenants import Tenant
from backend.models.usage.billing import TenantInvoice
from backend.modules.billing.charging import (
    STRIPE_MIN_CHARGE_MICROUSD,
    complete_charge,
    open_charge,
)
from backend.modules.billing.marketplace.client import marketplace_enabled
from backend.modules.billing.marketplace.daily import confirm_unsubscribed
from backend.modules.billing.plan_checkout import (
    LIVE_SUBSCRIPTION,
    expire_open_checkouts,
    subscription_statuses,
)
from backend.modules.billing.stripe_api import (
    BillingError,
    BillingNotConfigured,
    as_dict,
    stripe_client,
    stripe_enabled,
)
from backend.modules.metering.invoices import (
    InvoiceError,
    finalize_at_deletion,
    is_billable,
    month_bounds,
    previous_month,
)

logger = logging.getLogger(__name__)

#: Who froze the months billed at deletion, in each invoice's audit record.
DELETION_FINALIZER = "billing:organization-deleted"

#: Stripe errors that pass: the purge retries rather than drop unbilled usage.
_STRIPE_UNREACHABLE = (stripe.APIConnectionError, stripe.RateLimitError, stripe.APIError)

#: The audit event that records the charge of a deleted organization's final usage.
FINAL_USAGE_CHARGED = "tenant.final_usage_charged"

MARKETPLACE_STILL_BILLING = (
    "This organization's plan is billed through Microsoft Marketplace. Cancel the "
    "subscription in the Azure portal, then delete the organization here."
)


def end_billing_for_deletion(session: Session, tenant: Tenant) -> dict[str, Any]:
    """Stop every charge for ``tenant``; returns what was done, for the audit record.

    Raises ``BillingError`` when Microsoft still bills the organization and
    ``BillingNotConfigured`` when the service that bills it is not configured
    here, so its charges cannot be stopped. Stripe failures propagate.
    """
    if tenant.marketplace is not None:
        if not marketplace_enabled():
            raise BillingNotConfigured(
                "Microsoft Marketplace is not configured, so Lodge cannot confirm the "
                "subscription ended"
            )
        if not confirm_unsubscribed(session, tenant):
            raise BillingError(MARKETPLACE_STILL_BILLING)
        return {"biller": "microsoft", "canceled_subscriptions": []}
    if tenant.stripe_customer_id is None and tenant.stripe_subscription_id is None:
        return {"biller": None, "canceled_subscriptions": []}
    if not stripe_enabled():
        raise BillingNotConfigured(
            "Stripe is not configured, so this organization's subscription cannot be canceled"
        )
    return {"biller": "stripe", "canceled_subscriptions": _cancel_stripe(tenant)}


def _cancel_stripe(tenant: Tenant) -> list[str]:
    client = stripe_client()
    statuses: dict[str, str] = {}
    if tenant.stripe_customer_id is not None:
        expire_open_checkouts(client, tenant.stripe_customer_id)
        statuses = subscription_statuses(client, tenant.stripe_customer_id)
    linked = tenant.stripe_subscription_id
    if linked is not None and linked not in statuses:
        statuses[linked] = as_dict(client.subscriptions.retrieve(linked)).get("status") or ""
    live = [
        subscription_id for subscription_id, state in statuses.items() if state in LIVE_SUBSCRIPTION
    ]
    for subscription_id in live:
        client.subscriptions.cancel(subscription_id)
    return live


@dataclass
class FinalUsage:
    """What deletion froze to bill: the outcome for its audit record, and the
    finalized invoices' audit events, delivered once the caller commits."""

    outcome: dict[str, Any]
    audit_event_ids: list[str] = field(default_factory=list)


def _freeze_months(
    session: Session, tenant: Tenant, now: datetime
) -> tuple[list[TenantInvoice], list[str]]:
    """Freeze last month (when it was not closed yet) and this month up to ``now``."""
    current = month_bounds(now)[0]
    periods = [current]
    if month_bounds(to_aware_utc(tenant.created_at))[0] < current:
        periods.insert(0, previous_month(now))
    months: list[TenantInvoice] = []
    event_ids: list[str] = []
    for period in periods:
        invoice, event_id = finalize_at_deletion(
            session, tenant.id, period, now=now, operator=DELETION_FINALIZER
        )
        months.append(invoice)
        if event_id is not None:
            event_ids.append(event_id)
    return months, event_ids


def _uncollected(session: Session, tenant_id: uuid.UUID) -> list[TenantInvoice]:
    """Finalized months with an amount due that no Stripe invoice collects yet.

    Unlike ``charging.charge_group`` this applies no carry rule: deletion is
    the last chance to bill, so everything Stripe can charge is charged.
    """
    return list(
        session.exec(
            select(TenantInvoice)
            .where(
                TenantInvoice.tenant_id == tenant_id,
                TenantInvoice.status == "finalized",
                col(TenantInvoice.stripe_invoice_id).is_(None),
                col(TenantInvoice.payment_status).in_(["none", "deferred"]),
                TenantInvoice.total_microusd > 0,
            )
            .order_by(col(TenantInvoice.period_start))
            .with_for_update()
        ).all()
    )


def freeze_final_usage(session: Session, tenant: Tenant, *, now: datetime) -> FinalUsage:
    """Freeze what a Stripe-billed organization owes up to ``now``, in the
    deletion's transaction. Does not commit and does not call Stripe.

    The outcome's ``status`` is ``to_charge`` when the purge will charge it
    (``charge_final_usage``), else ``not_billed``, ``nothing_due``,
    ``below_stripe_minimum`` or ``failed`` (the months could not be frozen).
    ``unsettled`` lists usage that had not settled at ``now`` and is not
    billed. Never raises for billing: the deletion goes ahead regardless.
    """
    if tenant.marketplace is not None or tenant.stripe_customer_id is None:
        return FinalUsage({"status": "not_billed", "reason": "no_stripe_customer"})
    if not is_billable(tenant):
        return FinalUsage({"status": "not_billed", "reason": "no_billed_usage"})
    try:
        with session.begin_nested():
            months, event_ids = _freeze_months(session, tenant, now)
            group = _uncollected(session, tenant.id)
    except InvoiceError as exc:
        logger.warning("Final usage for deleted tenant %s was not frozen: %s", tenant.id, exc)
        # The savepoint rolled back, and with it the invoices and their audit rows.
        return FinalUsage({"status": "failed", "error": str(exc)})
    due = sum(row.total_microusd for row in group)
    if due == 0:
        status = "nothing_due"
    elif due < STRIPE_MIN_CHARGE_MICROUSD:
        # Stripe cannot charge less; the amount is forgiven with the organization.
        status = "below_stripe_minimum"
    else:
        status = "to_charge"
    outcome = {
        "status": status,
        "periods": [row.period_start.date().isoformat() for row in group],
        "amount_microusd": due,
        "unsettled": [
            {"period": row.period_start.date().isoformat(), **blocker}
            for row in months
            for blocker in row.unsettled
        ],
    }
    return FinalUsage(outcome, event_ids)


def _frozen_at_deletion(session: Session, tenant_id: uuid.UUID) -> bool:
    return (
        session.exec(
            select(TenantInvoice.id).where(
                TenantInvoice.tenant_id == tenant_id,
                TenantInvoice.finalized_by == DELETION_FINALIZER,
            )
        ).first()
        is not None
    )


def _opened(session: Session, tenant_id: uuid.UUID) -> list[str]:
    """Stripe invoices opened for the tenant and not yet charged."""
    return sorted(
        {
            stripe_invoice_id
            for stripe_invoice_id in session.exec(
                select(TenantInvoice.stripe_invoice_id).where(
                    TenantInvoice.tenant_id == tenant_id,
                    TenantInvoice.payment_status == "open",
                )
            ).all()
            if stripe_invoice_id is not None
        }
    )


def _charge_status(session: Session, stripe_invoice_ids: list[str]) -> str:
    statuses = set(
        session.exec(
            select(TenantInvoice.payment_status).where(
                col(TenantInvoice.stripe_invoice_id).in_(stripe_invoice_ids)
            )
        ).all()
    )
    if statuses == {"paid"}:
        return "paid"
    if "failed" in statuses:
        return "payment_failed"
    return "open"


def charge_final_usage(session: Session, tenant_id: uuid.UUID) -> dict[str, Any] | None:
    """Charge what deletion froze, on one Stripe invoice; commits as it goes.

    The purge calls this after it claims the tenant and before its rows go,
    so the charge happens only once the deletion has committed, and the
    frozen invoices' ids, which key Stripe's idempotency, are stable across a
    retried purge: a run that dies mid-charge is retried without charging
    twice. Records ``tenant.final_usage_charged`` with the outcome
    (``paid``, ``payment_failed``, ``open`` or ``failed``) and returns it, or
    returns None when deletion froze nothing or nothing is left to charge.
    A declined card or a request Stripe refuses never raises: the purge goes
    ahead, and an unpaid invoice stays open on the Stripe customer, where
    Stripe keeps retrying it. Stripe being unreachable (connection, rate
    limit, server error) raises, so the purge fails and retries.
    """
    tenant = session.get(Tenant, tenant_id)
    if (
        tenant is None
        or tenant.stripe_customer_id is None
        or not _frozen_at_deletion(session, tenant_id)
    ):
        return None
    outcome: dict[str, Any] = {}
    try:
        group = _uncollected(session, tenant_id)
        due = sum(row.total_microusd for row in group)
        if group and due >= STRIPE_MIN_CHARGE_MICROUSD:
            outcome.update(
                periods=[row.period_start.date().isoformat() for row in group],
                amount_microusd=due,
            )
            open_charge(session, tenant, group)
            # The Stripe invoice id survives a failure to charge it.
            session.commit()
        opened = _opened(session, tenant_id)
        if not opened:
            session.rollback()
            return None
        outcome["stripe_invoice_ids"] = opened
        for stripe_invoice_id in opened:
            complete_charge(session, tenant, stripe_invoice_id)
            session.commit()
        outcome["status"] = _charge_status(session, opened)
    except _STRIPE_UNREACHABLE:
        # Retried with the purge; the frozen invoices are still there.
        session.rollback()
        raise
    except (stripe.StripeError, BillingError, InvoiceError) as exc:
        session.rollback()
        logger.warning("Final usage charge for deleted tenant %s failed: %s", tenant_id, exc)
        outcome.update(status="failed", error=str(exc))
    with tenant_scope(tenant_id):
        record_event(
            session=session,
            event_type=FINAL_USAGE_CHARGED,
            target_type="tenant",
            target_id=str(tenant_id),
            required=True,
            details=outcome,
        )
    return outcome


__all__ = [
    "DELETION_FINALIZER",
    "FINAL_USAGE_CHARGED",
    "FinalUsage",
    "MARKETPLACE_STILL_BILLING",
    "charge_final_usage",
    "end_billing_for_deletion",
    "freeze_final_usage",
]
