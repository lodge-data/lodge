"""The plan a person chose on the pricing page, carried through signup.

The pricing page sends ``plan`` (``free``, ``starter`` or ``growth``) and,
for a paid plan, ``interval`` (``month`` or ``year``) to every signup path:
the email form, and the Google and Microsoft sign-in links. A signup with no
plan (every "Start building" link) or an unrecognized one starts the Growth
trial, like Hex's plain signup, so a stale or hand-edited link never blocks
a signup. Only the pricing page's Free button asks for Free.

Every organization is created on Free first. Then:

* ``growth`` (the default): a 14-day Growth trial with no card starts in the
  same transaction (``start_chosen_trial``). When it is refused (this email or
  organization already had one) the organization simply stays on Free.
* ``starter``: once the person is signed in, they are sent to Stripe Checkout
  for Starter (``open_starter_checkout``). Completing it starts the plan.
  Leaving it, or Stripe being unavailable, leaves them in their Free
  workspace, never on an error page.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass

from sqlmodel import Session

from backend.models.access.self_serve_signups import SelfServeSignup
from backend.models.tenants.tenants import Tenant
from backend.modules.billing.growth_trial import GrowthTrialRefused, start_growth_trial
from backend.modules.billing.plan_checkout import start_plan_checkout
from backend.modules.billing.plans import INTERVALS
from backend.modules.metering.alerts import notify_admins

logger = logging.getLogger(__name__)

FREE = "free"
STARTER = "starter"
GROWTH = "growth"
SIGNUP_PLANS: tuple[str, ...] = (FREE, STARTER, GROWTH)
DEFAULT_INTERVAL = "month"
#: Raised to system administrators when signup could not open Starter's Checkout.
CHECKOUT_FAILED_VERB = "tenant.signup.checkout_failed"


@dataclass(frozen=True)
class PlanChoice:
    """``plan`` is always one of ``SIGNUP_PLANS``; ``interval`` is set only for a paid plan.

    The default is what a signup with no plan gets: the Growth trial.
    """

    plan: str = GROWTH
    interval: str | None = DEFAULT_INTERVAL


def plan_choice(plan: object, interval: object) -> PlanChoice:
    """The choice the signup link sent: Free only when asked for, else Starter or Growth.

    No plan, or one Lodge does not offer, starts the Growth trial. A paid plan
    without a recognized interval is billed monthly.
    """
    chosen = plan.strip().lower() if isinstance(plan, str) else ""
    if chosen == FREE:
        return PlanChoice(plan=FREE, interval=None)
    if chosen != STARTER:
        chosen = GROWTH
    every = interval.strip().lower() if isinstance(interval, str) else ""
    return PlanChoice(
        plan=chosen, interval=every if every in INTERVALS else DEFAULT_INTERVAL
    )


def row_plan_choice(row: SelfServeSignup) -> PlanChoice:
    """The choice stored on a signup row (rows from before plans existed read as Free)."""
    if row.plan is None:
        return PlanChoice(plan=FREE, interval=None)
    return plan_choice(row.plan, row.billing_interval)


def start_chosen_trial(session: Session, row: SelfServeSignup, tenant: Tenant) -> bool:
    """Start the cardless Growth trial when the person chose Growth. Does not commit.

    Runs in a savepoint inside the provisioning transaction, after the Free
    plan is in force. A refusal rolls back only the trial and keeps the
    organization on Free. Returns whether a trial started.
    """
    if row_plan_choice(row).plan != GROWTH:
        return False
    try:
        with session.begin_nested():
            start_growth_trial(session, tenant)
    except GrowthTrialRefused as exc:
        logger.info("Signup %s chose the Growth trial; it stays on Free because: %s", row.id, exc)
        session.refresh(tenant)
        return False
    return True


def open_starter_checkout(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    signup_id: uuid.UUID,
    interval: str,
    return_path: str,
) -> str | None:
    """The Stripe Checkout page for Starter, or None when it cannot open. Commits.

    Called once the new organization exists and the person is signed in.
    Completing Checkout and leaving it both return to ``return_path``, the
    workspace's first page. Any failure (Stripe or its prices not configured,
    Stripe refusing the request) is logged, raised to system administrators,
    and answered with None, so the caller lands the person in their Free
    workspace instead.
    """
    try:
        tenant = session.get(Tenant, tenant_id, with_for_update=True)
        if tenant is None:
            raise LookupError(f"tenant {tenant_id} no longer exists")
        url = start_plan_checkout(session, tenant, STARTER, interval, return_path=return_path)
        session.commit()
        return url
    except Exception as exc:  # noqa: BLE001 - every failure lands the person on Free
        session.rollback()
        logger.exception("Signup %s could not open Starter Checkout: %s", signup_id, exc)
        _alert_checkout_failed(session, tenant_id=tenant_id, signup_id=signup_id)
        return None


def _alert_checkout_failed(session: Session, *, tenant_id: uuid.UUID, signup_id: uuid.UUID) -> None:
    try:
        notify_admins(
            session,
            tenant_id=tenant_id,
            tenant_admins=False,
            verb=CHECKOUT_FAILED_VERB,
            payload={"signup_id": str(signup_id), "plan": STARTER},
        )
        session.commit()
    except Exception:  # noqa: BLE001 - the alert must never strand the person either
        session.rollback()
        logger.exception("Could not notify operators that signup %s missed Checkout", signup_id)


__all__ = [
    "CHECKOUT_FAILED_VERB",
    "DEFAULT_INTERVAL",
    "FREE",
    "GROWTH",
    "PlanChoice",
    "SIGNUP_PLANS",
    "STARTER",
    "open_starter_checkout",
    "plan_choice",
    "row_plan_choice",
    "start_chosen_trial",
]
