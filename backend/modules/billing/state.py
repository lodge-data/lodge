"""A tenant's billing state, its read-only gate, and the spend cap.

``trialing`` and ``active`` tenants work normally (a trial within its hard
trial allowances). A failed payment, of the plan fee or of a usage invoice,
makes the tenant ``past_due``: work continues for ``GRACE`` while Stripe
retries the card. Still unpaid after that, or once Stripe gives up on the
invoice, the tenant is ``restricted`` and read-only. A paid invoice restores
it at once. A ``canceled`` tenant's plan subscription ended: it is read-only,
and its data is deleted ``RETENTION`` after the plan ended. Separately, a
tenant whose month-to-date rated usage reaches its spend cap is read-only
until the cap is raised or the month ends.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Literal

from sqlalchemy import exists, or_
from sqlmodel import Session, col, select

from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ops.audit_log import record_event
from backend.models.tenants.tenants import Tenant
from backend.models.usage.admissions import UsageAdmission
from backend.models.usage.billing import TenantInvoice
from backend.models.usage.events import UsageEvent
from backend.models.usage.token_usage import TokenUsage
from backend.modules.analytics import events as analytics_events
from backend.modules.metering.alerts import notify_admins
from backend.modules.metering.invoices import month_bounds, rate_month
from backend.modules.metering.write_gate import spend_cap_reached

logger = logging.getLogger(__name__)

BillingState = Literal["trialing", "active", "past_due", "restricted", "canceled"]

GRACE = timedelta(days=7)
RETENTION = timedelta(days=30)
BILLING_STATE_VERB = "tenant.billing.state"


def _admins_hear_of(previous: str, state: str) -> bool:
    """Whether administrators are told of this change.

    Starting a trial and a trial turning into a paid plan are routine (Stripe
    sends the receipt); a failed payment, read-only, a resolved payment and a
    plan that ended are not.
    """
    if state == "trialing":
        return False
    return not (state == "active" and previous == "trialing")


def set_billing_state(
    session: Session,
    tenant: Tenant,
    state: BillingState,
    *,
    reason: str,
    now: datetime | None = None,
) -> bool:
    """Move the tenant to ``state``, record it, and tell its administrators.

    Returns whether the state changed; a repeated transition is a no-op, so
    replayed webhooks and overlapping sweeps notify once.
    """
    if tenant.billing_state == state:
        return False
    previous = tenant.billing_state
    tenant.billing_state = state
    tenant.billing_state_changed_at = now or datetime.now(timezone.utc)
    session.add(tenant)
    with tenant_scope(tenant.id):
        record_event(
            session=session,
            event_type="tenant.billing.state_changed",
            actor_email=None,
            target_type="tenant",
            target_id=str(tenant.id),
            required=True,
            # The caller owns the transaction: a webhook commits its event
            # record together with every effect, or none of them.
            defer_commit=True,
            details={"from": previous, "to": state, "reason": reason},
        )
    if _admins_hear_of(previous, state):
        notify_admins(
            session,
            tenant_id=tenant.id,
            verb=BILLING_STATE_VERB,
            payload={
                "tenant_name": tenant.display_name or tenant.name,
                "state": state,
                "reason": reason,
            },
        )
    logger.info("Tenant %s billing state %s -> %s (%s)", tenant.id, previous, state, reason)
    _report_billing_state(session, tenant, previous=previous, state=state, reason=reason)
    return True


def _report_billing_state(
    session: Session, tenant: Tenant, *, previous: str, state: BillingState, reason: str
) -> None:
    """Report a billing-state change to analytics; sent only once the caller commits."""
    analytics_events.update_tenant_billing_group(
        tenant_id=tenant.id, billing_state=state, plan=tenant.plan, session=session
    )
    if state == "restricted":
        analytics_events.billing_restricted(tenant_id=tenant.id, reason=reason, session=session)
    elif state == "active" and previous in {"past_due", "restricted"}:
        analytics_events.billing_restored(tenant_id=tenant.id, session=session)


def has_failed_usage_invoice(session: Session, tenant_id: object) -> bool:
    """Whether a usage invoice of this tenant is still unpaid after a failed charge."""
    return (
        session.exec(
            select(TenantInvoice.id).where(
                TenantInvoice.tenant_id == tenant_id,
                TenantInvoice.payment_status == "failed",
            )
        ).first()
        is not None
    )


def restrict_overdue(session: Session, *, now: datetime | None = None) -> int:
    """Restrict every tenant that has stayed past due for the whole grace period."""
    now = now or datetime.now(timezone.utc)
    overdue = session.exec(
        select(Tenant)
        .where(
            Tenant.billing_state == "past_due",
            col(Tenant.billing_state_changed_at) <= now - GRACE,
        )
        .with_for_update()
    ).all()
    for tenant in overdue:
        set_billing_state(session, tenant, "restricted", reason="grace_period_ended", now=now)
    return len(overdue)


def refresh_month_to_date(session: Session, *, now: datetime | None = None) -> int:
    """Re-rate this month so far for every active capped tenant whose usage moved.

    A tenant is re-rated when its stored amount is missing or from an earlier
    month, or when anything ``rate_month`` reads (admissions, capacity gauges,
    AI token usage) changed since it was stored. Idle tenants cost one indexed
    existence check instead of a full re-rate and a row rewrite.
    """
    now = now or datetime.now(timezone.utc)
    start, _ = month_bounds(now)
    stored_at = col(Tenant.month_to_date_at)
    changed = or_(
        stored_at.is_(None),
        stored_at < start,
        exists().where(
            col(UsageAdmission.tenant_id) == col(Tenant.id),
            or_(
                col(UsageAdmission.started_at) > stored_at,
                col(UsageAdmission.settled_at) > stored_at,
            ),
        ),
        exists().where(
            col(UsageEvent.tenant_id) == col(Tenant.id), col(UsageEvent.emitted_at) > stored_at
        ),
        exists().where(
            col(TokenUsage.tenant_id) == col(Tenant.id), col(TokenUsage.created_at) > stored_at
        ),
    )
    tenants = session.exec(
        select(Tenant).where(
            Tenant.status == "active", col(Tenant.spend_cap_usd).is_not(None), changed
        )
    ).all()
    for tenant in tenants:
        refresh_tenant_month_to_date(session, tenant, now=now)
    session.flush()
    return len(tenants)


def refresh_tenant_month_to_date(
    session: Session, tenant: Tenant, *, now: datetime | None = None
) -> int:
    """Re-rate this month so far for one tenant and store it for the spend-cap gate.

    Reports ``spend_cap_reached`` when this refresh closes the gate.
    """
    now = now or datetime.now(timezone.utc)
    return _rerate(session, tenant, now, capped_before=spend_cap_reached(tenant, now))


def set_spend_cap(
    session: Session, tenant: Tenant, cap_usd: Decimal | None, *, now: datetime | None = None
) -> None:
    """Set the tenant's monthly spend cap and re-rate against it.

    Reports ``spend_cap_reached`` when the new cap closes a gate the old one
    left open. Removing the cap opens the gate, so nothing is re-rated.
    """
    now = now or datetime.now(timezone.utc)
    capped_before = spend_cap_reached(tenant, now)
    tenant.spend_cap_usd = cap_usd
    session.add(tenant)
    if cap_usd is not None:
        _rerate(session, tenant, now, capped_before=capped_before)


def _rerate(session: Session, tenant: Tenant, now: datetime, *, capped_before: bool) -> int:
    rated = rate_month(session, tenant, now, now=now)
    tenant.month_to_date_microusd = rated.total_microusd
    tenant.month_to_date_at = now
    session.add(tenant)
    if not capped_before and spend_cap_reached(tenant, now):
        analytics_events.spend_cap_reached(tenant_id=tenant.id, session=session)
    return rated.total_microusd
