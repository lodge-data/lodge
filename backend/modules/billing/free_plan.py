"""The Free plan: where every new self-serve organization starts.

Free costs nothing and has no subscription, card or end date. Its monthly
allowances (``FREE_PRESET``) are hard limits that refill on the first of each
month, except storage, which is a fixed cap. Lodge also pays for a small
amount of AI each month on one included model, granted as an ordinary AI
credit policy (``backend.modules.metering.ai_credits``). Once that is used up
a key the organization saved in AI settings takes over
(``after_allowance="customer_key"``); without one, AI waits for next month or
an upgrade.
"""

from __future__ import annotations

import logging

from sqlmodel import Session

from backend.core.middleware.tenant_context import tenant_scope
from backend.models.tenants.tenants import Tenant
from backend.modules.billing.plans import put_preset_in_force
from backend.modules.billing.state import set_billing_state
from backend.modules.metering import METRIC_DATABASE_BYTES, latest_usage, record_usage
from backend.modules.metering.ai_credits import build_credit_policy
from backend.modules.metering.ai_funding import funding_policy
from backend.modules.metering.policy import AIFundingPolicy
from backend.modules.metering.presets import FREE_AI_MONTHLY_USD, FREE_PRESET, PAID_PLAN_PRESETS
from backend.modules.tenants.settings import parse_settings, update_settings

logger = logging.getLogger(__name__)

#: The model Lodge pays for on Free, reached with Lodge's own key.
FREE_AI_PROVIDER = "azure_openai"
FREE_AI_MODEL = "gpt-6.1-terra"


class FreePlanError(ValueError):
    """The organization cannot be put on Free; the message says why."""


def start_free_plan(session: Session, tenant: Tenant) -> None:
    """Put the Free plan in force for ``tenant``, with its monthly AI credit.

    Sets ``plan="free"``, keeps the organization in good standing (``active``,
    no subscription), writes Free's allowances, seat and project caps, and
    grants the monthly AI credit. A cardless Growth trial that ran out moves
    here too (``growth_trial.move_trial_to_free``). Idempotent: a second call changes nothing,
    and AI funding the organization already has (an earlier credit, an
    operator's grant) is kept. Does not commit.

    The AI credit is granted in a savepoint after the plan is in force. When
    Lodge cannot fund the included model (its provider key or price is
    missing, say), that raises ``CreditGrantError`` and leaves the plan in
    force without the credit; ``grant_free_ai_credit`` retries it.
    """
    if tenant.marketplace is not None or (
        tenant.plan in PAID_PLAN_PRESETS
        and tenant.billing_state != "canceled"
        and not tenant.on_growth_trial
    ):
        raise FreePlanError("This organization pays for a plan, so it cannot move to Free.")
    put_preset_in_force(session, tenant, "free", FREE_PRESET, preserve_funding=True)
    set_billing_state(session, tenant, "active", reason="free_plan_started")
    _measure_new_database_usage(session, tenant)
    session.flush()
    grant_free_ai_credit(session, tenant)


def _measure_new_database_usage(session: Session, tenant: Tenant) -> None:
    """Record that an organization with no database measurement yet uses nothing.

    Free's database allowance is a hard cap, and worker jobs wait while the
    tenant's database usage is unknown. The scheduled sampler measures every
    tenant only every 30 minutes, so without this a new organization could
    not import anything until then. A new organization holds no rows, so zero
    is its true usage, and the next sample replaces it. An organization that
    already has a measurement keeps it.
    """
    with tenant_scope(tenant.id):
        if latest_usage(session, tenant_id=tenant.id, metric=METRIC_DATABASE_BYTES) is not None:
            return
        record_usage(
            session,
            tenant_id=tenant.id,
            metric=METRIC_DATABASE_BYTES,
            quantity=0,
            details={"source": "free_plan_started"},
        )


def grant_free_ai_credit(session: Session, tenant: Tenant) -> None:
    """Grant Free's monthly AI credit unless the organization already has Lodge-paid AI.

    Runs in a savepoint, so a refused grant (``CreditGrantError``) rolls back
    only itself. Does not commit.
    """
    with session.begin_nested():
        current = funding_policy(session, tenant.id, allow_inactive=True)
        if current is not None and current.mode == "funded":
            return
        policy = free_ai_credit_policy(session, tenant, current=current)
        updated = parse_settings(tenant.settings_json).model_copy(update={"ai_funding": policy})
        update_settings(session, tenant.id, settings=updated)
    logger.info("Granted the Free plan's monthly AI credit to tenant %s", tenant.id)


def free_ai_credit_policy(
    session: Session, tenant: Tenant, *, current: AIFundingPolicy | None
) -> AIFundingPolicy:
    """Free's AI funding: ``FREE_AI_MONTHLY_USD`` a month, then the organization's own key.

    The included amount is counted from the first of each month
    (``ai_funding.month_start``), so it refills every month.
    """
    policy = build_credit_policy(
        session,
        tenant.id,
        provider=FREE_AI_PROVIDER,
        model=FREE_AI_MODEL,
        monthly_usd=FREE_AI_MONTHLY_USD,
        current=current,
    )
    return policy.model_copy(update={"after_allowance": "customer_key"})


__all__ = [
    "FREE_AI_MODEL",
    "FREE_AI_PROVIDER",
    "FreePlanError",
    "free_ai_credit_policy",
    "grant_free_ai_credit",
    "start_free_plan",
]
