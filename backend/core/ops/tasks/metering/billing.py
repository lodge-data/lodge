"""Scheduled settlement sweep, allowance alerts, monthly invoice drafts, spend caps."""

from __future__ import annotations

import logging

from sqlmodel import Session

from backend.config import settings

logger = logging.getLogger(__name__)


def run_scheduled_reservation_expiry(session: Session) -> None:
    from backend.modules.metering.expiry import settle_expired_reservations
    from backend.modules.modeling.inference_metering import settle_stranded_inference
    from backend.modules.modeling.run_metering import settle_finished_model_runs

    if not settings.metering_enabled:
        return
    for settle in (
        settle_expired_reservations,
        settle_stranded_inference,
        settle_finished_model_runs,
    ):
        while settle(session):
            session.commit()
        session.commit()


# One tick folds at most this many batches (``FOLD_BATCH`` rows each) so it
# cannot hold the shared scheduler tick; a larger backlog continues next tick
# and stays exact meanwhile, because balance reads add unfolded rows.
_MAX_FOLD_BATCHES_PER_TICK = 40


def run_scheduled_usage_balance_fold(session: Session) -> int:
    """Fold settled usage admissions into the balance windows; returns rows folded."""
    from backend.modules.metering.balances import FOLD_BATCH, fold_settled_usage

    folded = 0
    for _ in range(_MAX_FOLD_BATCHES_PER_TICK):
        taken = fold_settled_usage(session)
        session.commit()
        folded += taken
        if taken < FOLD_BATCH:
            break
    else:
        logger.warning(
            "Usage balance fold backlog: folded %d rows this tick and more remain", folded
        )
    _refresh_spend_caps(session)
    return folded


def _refresh_spend_caps(session: Session) -> None:
    """Re-rate month to date for capped tenants after each fold.

    The spend-cap gate reads the stored amount, so a failure here keeps the
    previous minute's amount and is retried on the next fold.
    """
    from backend.modules.billing.tasks import run_spend_cap_refresh

    try:
        run_spend_cap_refresh(session)
    except Exception:
        session.rollback()
        logger.exception("Spend-cap refresh failed; it is retried on the next fold")


def run_scheduled_allowance_alerts(session: Session) -> None:
    from backend.modules.metering.alerts import send_allowance_alerts

    if not settings.metering_enabled:
        return
    send_allowance_alerts(session)
    session.commit()


def run_scheduled_invoice_drafts(session: Session) -> None:
    from backend.models.tenants.tenants import Tenant
    from backend.modules.metering.alerts import notify_admins
    from backend.modules.metering.invoices import draft_closed_months

    if not settings.metering_enabled:
        return
    for invoice in draft_closed_months(session):
        tenant = session.get(Tenant, invoice.tenant_id)
        if tenant is not None and tenant.stripe_customer_id:
            # Month close finalizes and charges Stripe-billed tenants itself.
            continue
        notify_admins(
            session,
            tenant_id=invoice.tenant_id,
            verb="tenant.invoice.drafted",
            tenant_admins=False,
            payload={
                "tenant_name": (tenant.display_name or tenant.name) if tenant else "?",
                "invoice_id": str(invoice.id),
                "period": invoice.period_start.strftime("%Y-%m"),
                "total_microusd": invoice.total_microusd,
            },
        )
        logger.info("Drafted invoice %s for tenant %s", invoice.id, invoice.tenant_id)
    session.commit()
