"""Apply a Stripe invoice's payment outcome to Lodge's invoices and the tenant.

Webhooks, the charge that follows month close, and the daily reconciliation
all report the same Stripe invoice states through these functions, so each
outcome is applied the same way whichever path sees it first. Every function
is idempotent.
"""

from __future__ import annotations

from collections.abc import Collection
from datetime import datetime, timezone
from typing import Any, Literal

from sqlmodel import Session, col, select

from backend.models.tenants.tenants import Tenant
from backend.models.usage.billing import TenantInvoice
from backend.modules.analytics import events as analytics_events
from backend.modules.billing.plans import sync_subscription
from backend.modules.billing.state import has_failed_usage_invoice, set_billing_state
from backend.modules.billing.stripe_api import stripe_time

Outcome = Literal["paid", "payment_failed", "uncollectible", "void", "open"]


def outcome_of(stripe_invoice: dict[str, Any]) -> Outcome:
    """What a Stripe invoice's current state means for collection."""
    status = stripe_invoice.get("status")
    if status == "paid":
        return "paid"
    if status == "uncollectible":
        return "uncollectible"
    if status == "void":
        return "void"
    if status == "open" and int(stripe_invoice.get("attempt_count") or 0) > 0:
        return "payment_failed"
    return "open"


def _rows(session: Session, stripe_invoice_id: str) -> list[TenantInvoice]:
    return list(
        session.exec(
            select(TenantInvoice)
            .where(TenantInvoice.stripe_invoice_id == stripe_invoice_id)
            .with_for_update()
        ).all()
    )


def _https_url(value: object) -> str | None:
    """The URL when it is https; the invoice page renders it as a link."""
    return value if isinstance(value, str) and value.startswith("https://") else None


def apply_invoice(
    session: Session,
    stripe_invoice: dict[str, Any],
    outcome: Outcome,
    *,
    now: datetime | None = None,
    error_code: str | None = None,
) -> Tenant | None:
    """Record ``outcome`` for every Lodge invoice this Stripe invoice charges.

    Returns the tenant, or None when the Stripe invoice charges no Lodge
    invoice (one created by hand in the Stripe dashboard). ``error_code`` is
    Stripe's code for a failed charge, when the caller saw one.
    """
    now = now or datetime.now(timezone.utc)
    rows = _rows(session, stripe_invoice["id"])
    if not rows:
        return None
    tenant = session.exec(
        select(Tenant).where(Tenant.id == rows[0].tenant_id).with_for_update()
    ).one()
    status = {
        "paid": "paid",
        "payment_failed": "failed",
        "uncollectible": "failed",
        "void": "void",
        "open": "open",
    }[outcome]
    for row in rows:
        # A paid or voided invoice is final; a late failure event never reopens it.
        if row.payment_status in {"paid", "void"}:
            continue
        # An open invoice with no attempt yet says nothing new about a
        # charge that already failed.
        if outcome == "open" and row.payment_status == "failed":
            continue
        previous_status = row.payment_status
        row.payment_status = status
        row.hosted_invoice_url = _https_url(stripe_invoice.get("hosted_invoice_url")) or (
            row.hosted_invoice_url
        )
        if outcome == "paid":
            paid_at = (stripe_invoice.get("status_transitions") or {}).get("paid_at")
            row.paid_at = stripe_time(paid_at) or now
        session.add(row)
        if status != previous_status:
            _report_payment(session, row, outcome, error_code=error_code)
    session.flush()
    if tenant.billing_state == "canceled":
        # The plan ended; the organization stays read-only whatever its
        # final usage invoice does.
        return tenant
    if outcome == "uncollectible":
        set_billing_state(session, tenant, "restricted", reason="invoice_uncollectible", now=now)
    elif outcome == "payment_failed" and tenant.billing_state == "active":
        set_billing_state(session, tenant, "past_due", reason="payment_failed", now=now)
    elif outcome in {"paid", "void"} and tenant.billing_state in {"past_due", "restricted"}:
        if not has_failed_usage_invoice(session, tenant.id):
            _restore(session, tenant, reason=f"invoice_{outcome}", now=now)
    return tenant


def _report_payment(
    session: Session, row: TenantInvoice, outcome: Outcome, *, error_code: str | None
) -> None:
    """Report a Lodge invoice that just became paid or failed; sent once the caller commits.

    Only a change of payment status reports, so a replayed webhook or a
    reconciliation that sees the same outcome again sends nothing.
    """
    if outcome == "paid":
        analytics_events.invoice_paid(
            tenant_id=row.tenant_id,
            invoice_id=row.id,
            amount_microusd=max(row.total_microusd, 0),
            session=session,
        )
    elif outcome in {"payment_failed", "uncollectible"}:
        analytics_events.payment_failed(
            tenant_id=row.tenant_id,
            invoice_id=row.id,
            error_code=error_code or ("uncollectible" if outcome == "uncollectible" else None),
            session=session,
        )


def _restore(session: Session, tenant: Tenant, *, reason: str, now: datetime) -> None:
    """Lift a usage-invoice failure: back to what the plan subscription says, else active."""
    if tenant.stripe_subscription_id:
        sync_subscription(session, tenant)
    else:
        set_billing_state(session, tenant, "active", reason=reason, now=now)


def stripe_invoice_ids(
    session: Session, statuses: Collection[str], tenant_id: Any | None = None
) -> list[str]:
    """Distinct Stripe invoice ids of Lodge invoices in ``statuses``, optionally one tenant's."""
    query = select(TenantInvoice.stripe_invoice_id).where(
        col(TenantInvoice.payment_status).in_(list(statuses)),
        col(TenantInvoice.stripe_invoice_id).is_not(None),
    )
    if tenant_id is not None:
        query = query.where(TenantInvoice.tenant_id == tenant_id)
    return sorted({row for row in session.exec(query.distinct()).all() if row is not None})


def failed_stripe_invoices(session: Session, tenant_id: Any) -> list[str]:
    """Stripe invoices of this tenant whose last payment attempt failed."""
    return stripe_invoice_ids(session, ["failed"], tenant_id)
