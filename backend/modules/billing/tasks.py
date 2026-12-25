"""Scheduled billing work: month close, reconciliation, retention, dunning, spend caps.

Each tenant is processed in its own transaction, so one tenant's Stripe or
data error is logged and retried on the next run without holding the rest.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable, Sequence
from datetime import datetime, timezone
from typing import TypeVar

from sqlmodel import Session, select

from backend.models.tenants.tenants import Tenant
from backend.models.usage.billing import TenantInvoice
from backend.modules.billing.charging import (
    charge_group,
    complete_charge,
    finalize_month,
    open_charge,
    stripe_tenants,
)
from backend.modules.billing.marketplace import daily as marketplace_daily
from backend.modules.billing.marketplace.client import marketplace_enabled
from backend.modules.billing.payments import apply_invoice, outcome_of, stripe_invoice_ids
from backend.modules.billing.plans import subscription_tenants, sync_subscription
from backend.modules.billing.retention import delete_expired, retention_due
from backend.modules.billing.state import refresh_month_to_date, restrict_overdue
from backend.modules.billing.stripe_api import as_dict, stripe_client, stripe_enabled

logger = logging.getLogger(__name__)

T = TypeVar("T")


def _each(session: Session, items: Sequence[T], work: Callable[[T], None], label: str) -> int:
    done = 0
    for item in items:
        try:
            work(item)
            session.commit()
            done += 1
        except Exception:
            session.rollback()
            logger.exception("%s failed for %s; it is retried on the next run", label, item)
    return done


def close_months(session: Session, *, now: datetime | None = None) -> int:
    """Finalize and charge last month for every Stripe-billed tenant."""
    if not stripe_enabled():
        return 0
    now = now or datetime.now(timezone.utc)

    def close(tenant_id: uuid.UUID) -> None:
        invoice = finalize_month(session, tenant_id, now=now)
        if invoice is None:
            return
        group = charge_group(session, invoice)
        session.commit()
        if not group:
            return
        tenant = session.get(Tenant, tenant_id)
        if tenant is None:
            return
        stripe_invoice_id = open_charge(session, tenant, group)
        session.commit()
        complete_charge(session, tenant, stripe_invoice_id)

    return _each(session, stripe_tenants(session), close, "Month close")


def reconcile_open_invoices(session: Session) -> int:
    """Re-read every unsettled Stripe invoice so a missed webhook cannot strand a tenant.

    An invoice still in draft (a charge interrupted before finalize) is
    completed here.
    """
    if not stripe_enabled():
        return 0
    open_ids = stripe_invoice_ids(session, ["open", "failed"])
    client = stripe_client()

    def reconcile(stripe_invoice_id: str) -> None:
        current = as_dict(client.invoices.retrieve(stripe_invoice_id))
        if current.get("status") == "draft":
            row = session.exec(
                select(TenantInvoice).where(TenantInvoice.stripe_invoice_id == stripe_invoice_id)
            ).first()
            tenant = session.get(Tenant, row.tenant_id) if row else None
            if tenant is not None:
                complete_charge(session, tenant, stripe_invoice_id)
            return
        apply_invoice(session, current, outcome_of(current))

    return _each(session, open_ids, reconcile, "Stripe reconciliation")


def reconcile_subscriptions(session: Session) -> int:
    """Re-read every live plan subscription so a missed webhook cannot leave a stale plan."""
    if not stripe_enabled():
        return 0

    def reconcile(tenant_id: uuid.UUID) -> None:
        tenant = session.exec(
            select(Tenant).where(Tenant.id == tenant_id).with_for_update()
        ).first()
        if tenant is not None:
            sync_subscription(session, tenant)

    return _each(session, subscription_tenants(session), reconcile, "Subscription reconciliation")


def reconcile_marketplace_subscriptions(session: Session) -> int:
    """Re-read every live Microsoft Marketplace subscription; activate any still pending."""
    if not marketplace_enabled():
        return 0

    def reconcile(row_id: uuid.UUID) -> None:
        marketplace_daily.reconcile(session, row_id)

    return _each(
        session, marketplace_daily.reconcilable(session), reconcile, "Marketplace reconciliation"
    )


def delete_expired_organizations(session: Session) -> int:
    """Delete self-serve organizations 30 days after their plan ended.

    Each organization is checked against the service that bills it, and
    one whose biller is not configured here is left alone.
    """
    if not (stripe_enabled() or marketplace_enabled()):
        return 0
    deleted = 0

    def delete(tenant_id: uuid.UUID) -> None:
        nonlocal deleted
        deleted += delete_expired(session, tenant_id)

    _each(session, retention_due(session), delete, "Retention deletion")
    return deleted


def run_daily_billing(session: Session) -> None:
    """Reconcile plans, close last month, reconcile invoices, then delete expired organizations.

    Subscriptions are re-read first so month close sees each tenant's current
    plan, and deletion runs last so it sees the month close it waits for.
    """
    subscriptions = reconcile_subscriptions(session) + reconcile_marketplace_subscriptions(session)
    closed = close_months(session)
    reconciled = reconcile_open_invoices(session)
    deleted = delete_expired_organizations(session)
    if subscriptions or closed or reconciled or deleted:
        logger.info(
            "Billing: %d subscriptions synced, %d months closed, %d invoices reconciled, "
            "%d organizations deleted",
            subscriptions,
            closed,
            reconciled,
            deleted,
        )


def run_dunning(session: Session) -> None:
    """Restrict tenants whose grace period after a failed payment has ended."""
    restricted = restrict_overdue(session)
    session.commit()
    if restricted:
        logger.info("Billing: restricted %d tenants after the grace period", restricted)


def run_spend_cap_refresh(session: Session) -> None:
    """Re-rate month to date for capped tenants; the spend-cap gate reads it."""
    refresh_month_to_date(session)
    session.commit()
