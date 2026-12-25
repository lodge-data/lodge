"""Daily reconciliation of Microsoft Marketplace subscriptions with Microsoft's own record.

Microsoft retries a webhook for eight hours. Past that, or for an
activation that failed on the landing page, the daily run re-reads every
configured subscription that has not ended: a purchase still waiting for
activation is activated, and a plan or state that changed is mirrored.
"""

from __future__ import annotations

import logging
import uuid

from sqlmodel import Session, col, select

from backend.models.tenants.tenants import Tenant
from backend.models.usage.billing import MarketplaceSubscription
from backend.modules.billing.marketplace import client
from backend.modules.billing.marketplace.subscriptions import (
    MICROSOFT,
    change_plan,
    lodge_status,
    mark_activated,
    mirror_status,
    subscription_row,
    tenant_subscription,
)

logger = logging.getLogger(__name__)


def _microsoft_subscription(external_id: str) -> client.Subscription | None:
    """Microsoft's record of the subscription; None once Microsoft no longer has it (ended)."""
    try:
        return client.get_subscription(external_id)
    except client.MarketplaceApiError as exc:
        if exc.status == 404:
            return None
        raise


def _status(subscription: client.Subscription | None) -> str:
    return "unsubscribed" if subscription is None else lodge_status(subscription.status)


def reconcilable(session: Session) -> list[uuid.UUID]:
    """Subscriptions with an organization whose subscription has not ended."""
    return list(
        session.exec(
            select(MarketplaceSubscription.id).where(
                MarketplaceSubscription.marketplace == MICROSOFT,
                col(MarketplaceSubscription.tenant_id).is_not(None),
                MarketplaceSubscription.status != "unsubscribed",
            )
        ).all()
    )


def reconcile(session: Session, row_id: uuid.UUID) -> None:
    """Bring one subscription and its organization in line with Microsoft. The caller commits.

    Microsoft is called before the row is locked, so a slow Microsoft never
    holds a lock a webhook for the same subscription waits on.
    """
    external_id = session.exec(
        select(MarketplaceSubscription.external_id).where(MarketplaceSubscription.id == row_id)
    ).first()
    if external_id is None:
        return
    subscription = _microsoft_subscription(external_id)
    status = _status(subscription)
    if status == "pending":
        client.activate(external_id)
    row = subscription_row(session, external_id)
    if row is None or row.tenant_id is None:
        return
    if status == "pending":
        mark_activated(session, row)
        logger.info("Activated Microsoft subscription %s on reconciliation", external_id)
        return
    if subscription is not None and subscription.plan_id != row.plan_id:
        # An unknown plan is logged by change_plan, and the current plan is kept.
        change_plan(session, row, subscription.plan_id)
    if status != row.status:
        mirror_status(session, row, status, reason="microsoft_reconciled")


def confirm_unsubscribed(session: Session, tenant: Tenant) -> bool:
    """Whether Microsoft still reports the organization's subscription as ended.

    Retention deletion asks this first, so a missed Reinstate never deletes a
    paying organization. A subscription Microsoft reports as live again is
    mirrored, which lifts the cancellation.
    """
    row = tenant_subscription(session, tenant.id)
    if row is None:
        logger.error("Microsoft-billed tenant %s has no subscription; it is kept", tenant.id)
        return False
    status = _status(_microsoft_subscription(row.external_id))
    if status != "unsubscribed":
        mirror_status(session, row, status, reason="microsoft_reconciled")
        return False
    return True


__all__ = ["confirm_unsubscribed", "reconcilable", "reconcile"]
