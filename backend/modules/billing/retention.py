"""Delete a self-serve organization ``RETENTION`` after its plan ended.

A canceled organization is read-only and keeps its data so it can export it.
Once the retention period has passed, the subscription is re-read from the
service that bills it (a missed webhook must never delete a paying
organization). A Stripe-billed organization's last month of usage must also
be closed and its charge attempted; a Microsoft-billed one owes Lodge
nothing beyond Microsoft's flat fee. Then the organization's stored files,
data tables and every row it owns are deleted (``purge_organization``).
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone

from sqlmodel import Session, col, select

from backend.models.tenants.tenants import Tenant
from backend.models.usage.billing import TenantInvoice
from backend.modules.billing.marketplace.client import marketplace_enabled
from backend.modules.billing.marketplace.daily import confirm_unsubscribed
from backend.modules.billing.marketplace.subscriptions import MICROSOFT
from backend.modules.billing.plans import sync_subscription
from backend.modules.billing.state import RETENTION
from backend.modules.billing.stripe_api import stripe_enabled
from backend.modules.metering.invoices import month_bounds
from backend.modules.tenants.organization_purge import purge_organization

logger = logging.getLogger(__name__)


def retention_due(session: Session, *, now: datetime | None = None) -> list[uuid.UUID]:
    """Self-serve organizations whose plan ended more than ``RETENTION`` ago."""
    now = now or datetime.now(timezone.utc)
    return list(
        session.exec(
            select(Tenant.id).where(
                Tenant.status == "active",
                Tenant.plan != "enterprise",
                Tenant.billing_state == "canceled",
                col(Tenant.canceled_at) <= now - RETENTION,
            )
        ).all()
    )


def _last_month_closed(session: Session, tenant: Tenant) -> bool:
    """Whether the month the plan ended in is finalized and no charge is still open."""
    assert tenant.canceled_at is not None
    final_period = month_bounds(tenant.canceled_at)[0]
    rows = session.exec(
        select(
            TenantInvoice.period_start, TenantInvoice.status, TenantInvoice.payment_status
        ).where(TenantInvoice.tenant_id == tenant.id)
    ).all()
    closed = any(
        period == final_period and status == "finalized" for period, status, _payment in rows
    )
    return closed and not any(payment == "open" for _period, _status, payment in rows)


def delete_expired(session: Session, tenant_id: uuid.UUID, *, now: datetime | None = None) -> bool:
    """Delete one organization whose retention ended; False when it must wait.

    ``purge_organization`` commits the deletion request with its claim, then
    removes stored files and tables before the rows. A failure after that
    leaves the tenant requested for purge, and ``organization_purge_1m``
    finishes it.
    """
    now = now or datetime.now(timezone.utc)
    tenant = session.exec(select(Tenant).where(Tenant.id == tenant_id).with_for_update()).first()
    if tenant is None or tenant.billing_state != "canceled" or tenant.plan == "enterprise":
        return False
    if tenant.marketplace == MICROSOFT:
        if not marketplace_enabled():
            return False
        if not confirm_unsubscribed(session, tenant):
            logger.warning("Tenant %s is no longer canceled in Microsoft; it is kept", tenant_id)
            return False
    else:
        if not stripe_enabled():
            return False
        sync_subscription(session, tenant)
    if tenant.billing_state != "canceled" or tenant.canceled_at is None:
        logger.warning("Tenant %s is no longer canceled; it is kept", tenant_id)
        return False
    if tenant.canceled_at > now - RETENTION:
        return False
    if tenant.marketplace is None and not _last_month_closed(session, tenant):
        logger.warning("Tenant %s retention ended; deletion waits for its last invoice", tenant_id)
        return False
    tenant.status = "deleted"
    tenant.deleted_at = now
    # A purge that fails after this commits is finished by organization_purge_1m.
    tenant.purge_requested_at = now
    session.add(tenant)
    session.flush()
    purge_organization(session, tenant_id)
    logger.info("Deleted tenant %s, %s after its plan ended", tenant_id, RETENTION)
    return True
