"""The included monthly AI credit at signup, and the sweep that retries a refused grant.

``start_free_plan`` puts the plan in force first and grants the credit in a
savepoint. When Lodge cannot fund the included model at that moment (its
provider key or price is missing, say) the grant raises ``CreditGrantError``
and the organization is still created on Free, without the credit. The
reason is kept on the signup, operators are alerted once, and
``retry_free_ai_credits`` grants it as soon as it can. A cardless Growth
trial is funded by the same credit, so the sweep grants it to trial
organizations too.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone

from sqlmodel import Session, col, select

from backend.models.access.self_serve_signups import SelfServeSignup
from backend.models.tenants.tenants import Tenant
from backend.modules.billing.free_plan import (
    FREE_AI_MODEL,
    FREE_AI_PROVIDER,
    grant_free_ai_credit,
    start_free_plan,
)
from backend.modules.metering.ai_credits import CreditGrantError, check_credit_models
from backend.modules.metering.alerts import notify_admins
from backend.modules.metering.presets import FREE_PRESET

logger = logging.getLogger(__name__)


def check_signup_credits(session: Session) -> None:
    """Refuse signup while Lodge cannot fund the Free plan's included model at all."""
    check_credit_models(session, provider=FREE_AI_PROVIDER, model=FREE_AI_MODEL)


def _record_refusal(session: Session, row: SelfServeSignup, tenant: Tenant, exc: Exception) -> None:
    logger.error("Signup %s Free AI credit refused: %s", row.id, exc)
    row.credit_grant_error = f"{type(exc).__name__}: {exc}"
    if row.credit_alerted:
        return
    try:
        with session.begin_nested():
            notify_admins(
                session,
                tenant_id=tenant.id,
                tenant_admins=False,
                verb="tenant.signup.credits_failed",
                payload={"signup_id": str(row.id)},
            )
            row.credit_alerted = True
    except Exception:
        logger.exception("Could not notify operators about signup %s", row.id)


def start_signup_free_plan(session: Session, row: SelfServeSignup, tenant: Tenant) -> None:
    """Put ``tenant`` on Free; a refused AI credit is kept for the retry sweep. Does not commit."""
    try:
        start_free_plan(session, tenant)
    except CreditGrantError as exc:
        _record_refusal(session, row, tenant, exc)
    else:
        row.credit_grant_error = None
    session.add(row)


def _funded_by_free_credit(tenant: Tenant) -> bool:
    return tenant.plan == FREE_PRESET.key or tenant.on_growth_trial


def retry_free_ai_credits(session: Session, *, limit: int = 50) -> dict[str, int]:
    """Grant each refused included AI credit once Lodge can fund it. Commits per signup.

    Rows that keep failing rotate behind the others, so one stuck grant never
    starves the rest.
    """
    counts: dict[str, int] = {}
    started = datetime.now(timezone.utc)
    for _ in range(limit):
        row = session.exec(
            select(SelfServeSignup)
            .where(
                col(SelfServeSignup.credit_grant_error).is_not(None),
                col(SelfServeSignup.tenant_id).is_not(None),
                SelfServeSignup.status == "provisioned",
                SelfServeSignup.updated_at < started,
            )
            .order_by(col(SelfServeSignup.updated_at))
            .limit(1)
            .with_for_update(skip_locked=True)
        ).first()
        if row is None:
            break
        tenant = session.get(Tenant, row.tenant_id, with_for_update=True)
        if tenant is None or tenant.status != "active" or not _funded_by_free_credit(tenant):
            # The organization is gone or now pays for a plan; the credit no longer applies.
            row.credit_grant_error = None
            outcome = "not_free"
        else:
            try:
                grant_free_ai_credit(session, tenant)
            except CreditGrantError as exc:
                _record_refusal(session, row, tenant, exc)
                outcome = "retry"
            else:
                row.credit_grant_error = None
                outcome = "granted"
        row.updated_at = datetime.now(timezone.utc)
        session.add(row)
        session.commit()
        counts[outcome] = counts.get(outcome, 0) + 1
    return counts


__all__ = ["check_signup_credits", "retry_free_ai_credits", "start_signup_free_plan"]
