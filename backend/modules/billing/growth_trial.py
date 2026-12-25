"""The cardless 14-day Growth trial a new organization can start from the pricing page.

A trial is ``Tenant.plan`` ``growth`` while ``billing_state`` is ``trialing``
with no subscription (``Tenant.on_growth_trial``). It has Growth's features,
seats, projects and allowances, but every allowance is a hard limit
(``GROWTH_TRIAL_PRESET``), so the trial is never billed. AI is funded by the
same monthly included-AI credit as Free, after which a key the organization
saved takes over.

Each trial is recorded in ``growth_trials``, one row per organization and per
administrator email, and the row outlives the organization, so neither can
start a second trial.

A trial ends one of two ways:

* An administrator upgrades (Stripe Checkout for Starter or Growth, no
  further trial). When the webhook links the subscription,
  ``end_trial_on_upgrade`` records the trial as upgraded.
* It runs out. The daily ``expire_growth_trials`` sweep moves the
  organization to Free (``free_plan.start_free_plan``). Its data stays.
  Projects and people past Free's limits stay too, but adding new ones is
  refused with ``free_limit_reached``.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, col, select

from backend.core.middleware.tenant_context import tenant_scope
from backend.models.access.users import User
from backend.models.tenants.growth_trials import GrowthTrial
from backend.models.tenants.tenants import Tenant
from backend.modules.analytics import events as analytics_events
from backend.modules.billing.free_plan import grant_free_ai_credit, start_free_plan
from backend.modules.billing.plans import put_preset_in_force
from backend.modules.billing.state import set_billing_state
from backend.modules.metering.ai_credits import CreditGrantError
from backend.modules.metering.presets import GROWTH_TRIAL_DAYS, GROWTH_TRIAL_PRESET

logger = logging.getLogger(__name__)

#: Why a trial cannot start, as ``GrowthTrialRefused.code``.
ORGANIZATION_HAD_TRIAL = "organization_had_trial"
EMAIL_HAD_TRIAL = "email_had_trial"
NOT_ON_FREE = "not_on_free"
NO_VERIFIED_ADMIN = "no_verified_admin"


class GrowthTrialRefused(ValueError):
    """The organization cannot start a Growth trial.

    ``code`` is stable for callers and ``str(exc)`` is plain text a person
    can read.
    """

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def start_growth_trial(
    session: Session, tenant: Tenant, *, now: datetime | None = None
) -> GrowthTrial:
    """Start ``tenant``'s 14-day Growth trial and return its record. Does not commit.

    The organization must be on Free (``start_free_plan`` runs first at
    signup) and have an administrator whose email is verified. Refused with
    ``GrowthTrialRefused`` when the organization, or that administrator's
    email, already had a Growth trial. Idempotent: calling it again during
    the same trial returns the running trial and changes nothing.
    """
    now = now or datetime.now(timezone.utc)
    existing = _trial_of(session, tenant.id)
    if existing is not None:
        if existing.ended_at is None and tenant.on_growth_trial:
            return existing
        raise GrowthTrialRefused(
            ORGANIZATION_HAD_TRIAL, "This organization already had its Growth trial."
        )
    if tenant.plan != "free" or tenant.marketplace is not None:
        raise GrowthTrialRefused(NOT_ON_FREE, "Only an organization on Free can start a trial.")
    email = _verified_admin_email(session, tenant)
    if session.exec(select(GrowthTrial.id).where(GrowthTrial.email == email)).first():
        raise GrowthTrialRefused(EMAIL_HAD_TRIAL, "This email already had a Growth trial.")
    trial = GrowthTrial(
        tenant_id=tenant.id,
        email=email,
        started_at=now,
        ends_at=now + timedelta(days=GROWTH_TRIAL_DAYS),
    )
    try:
        with session.begin_nested():
            session.add(trial)
            session.flush()
    except IntegrityError as exc:
        # Another request recorded a trial for this organization or email first.
        raise GrowthTrialRefused(
            EMAIL_HAD_TRIAL, "This organization or email already had a Growth trial."
        ) from exc
    put_preset_in_force(session, tenant, "growth", GROWTH_TRIAL_PRESET, preserve_funding=True)
    tenant.trial_ends_at = trial.ends_at
    session.add(tenant)
    set_billing_state(session, tenant, "trialing", reason="growth_trial_started", now=now)
    session.flush()
    _ensure_ai_credit(session, tenant)
    analytics_events.trial_started(
        tenant_id=tenant.id, plan="growth", billing_interval="", session=session
    )
    logger.info("Started a Growth trial for tenant %s until %s", tenant.id, trial.ends_at)
    return trial


def _ensure_ai_credit(session: Session, tenant: Tenant) -> None:
    """Grant the monthly included-AI credit if Free's grant did not land.

    A refused grant keeps the trial: the organization runs on its own key
    until the credit sweep (``self_serve_credits``) grants it.
    """
    try:
        grant_free_ai_credit(session, tenant)
    except CreditGrantError:
        logger.warning(
            "The Growth trial for tenant %s started without its AI credit; it is retried",
            tenant.id,
            exc_info=True,
        )


def _trial_of(session: Session, tenant_id: uuid.UUID) -> GrowthTrial | None:
    return session.exec(select(GrowthTrial).where(GrowthTrial.tenant_id == tenant_id)).first()


_GMAIL_DOMAINS = frozenset({"gmail.com", "googlemail.com"})


def trial_email_key(email: str) -> str:
    """The inbox an address delivers to, so one inbox gets one trial.

    Lowercased, with a ``+tag`` dropped (every major provider delivers
    ``dana+2@`` to ``dana@``), and for Gmail the dots dropped and
    ``googlemail.com`` read as ``gmail.com``, which Gmail treats the same.
    """
    local, _, domain = email.strip().lower().rpartition("@")
    local = local.split("+", 1)[0]
    if domain in _GMAIL_DOMAINS:
        local, domain = local.replace(".", ""), "gmail.com"
    return f"{local}@{domain}"


def email_had_trial(session: Session, email: str, *, other_than: uuid.UUID) -> bool:
    """Whether ``email``'s inbox had a Growth trial in an organization other than ``other_than``.

    The same check ``start_growth_trial`` refuses on, for telling the person
    why they are on Free. Ask it only for the signed-in person's own email.
    """
    return (
        session.exec(
            select(GrowthTrial.id).where(
                GrowthTrial.email == trial_email_key(email),
                col(GrowthTrial.tenant_id).is_distinct_from(other_than),
            )
        ).first()
        is not None
    )


def _verified_admin_email(session: Session, tenant: Tenant) -> str:
    """The inbox key (``trial_email_key``) of the organization's first
    administrator's verified email."""
    with tenant_scope(tenant.id):
        email = session.exec(
            select(User.email)
            .where(
                User.tenant_id == tenant.id,
                col(User.is_admin).is_(True),
                col(User.is_active).is_(True),
                col(User.email_verified_at).is_not(None),
            )
            .order_by(col(User.created_at), col(User.id))
            .limit(1)
        ).first()
    if not email:
        raise GrowthTrialRefused(
            NO_VERIFIED_ADMIN, "A Growth trial needs an administrator with a verified email."
        )
    return trial_email_key(email)


def end_trial_on_upgrade(session: Session, tenant: Tenant, *, now: datetime | None = None) -> bool:
    """Record ``tenant``'s running Growth trial as upgraded; returns whether one was running.

    Called when a Checkout subscription is linked. The subscription itself
    puts the paid plan in force. Does not commit.
    """
    trial = _trial_of(session, tenant.id)
    if trial is None or trial.ended_at is not None:
        return False
    trial.ended_at = now or datetime.now(timezone.utc)
    trial.outcome = "upgraded"
    session.add(trial)
    session.flush()
    return True


@dataclass(frozen=True)
class ExpirySweep:
    """What one run of ``expire_growth_trials`` did."""

    moved_to_free: int = 0
    upgraded: int = 0
    organizations_deleted: int = 0
    failed: int = 0


def expire_growth_trials(
    session: Session, *, now: datetime | None = None, limit: int = 500
) -> ExpirySweep:
    """Move every Growth trial that ran out without an upgrade to Free. Commits per trial.

    The daily scheduled task. A trial whose organization chose a plan is
    closed as upgraded, one whose organization was deleted as
    ``organization_deleted``. One trial's failure is logged and retried on
    the next run without holding the rest.
    """
    now = now or datetime.now(timezone.utc)
    moved = upgraded = deleted = failed = 0
    skipped: set[uuid.UUID] = set()
    for _ in range(limit):
        query = (
            select(GrowthTrial)
            .where(col(GrowthTrial.ended_at).is_(None), GrowthTrial.ends_at <= now)
            .order_by(col(GrowthTrial.ends_at), col(GrowthTrial.id))
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        if skipped:
            query = query.where(col(GrowthTrial.id).not_in(skipped))
        trial = session.exec(query).first()
        if trial is None:
            break
        trial_id = trial.id
        try:
            outcome = _close_expired(session, trial, now=now)
            session.commit()
        except Exception:
            session.rollback()
            skipped.add(trial_id)
            failed += 1
            logger.exception(
                "Ending Growth trial %s failed; it is retried on the next run", trial_id
            )
            continue
        if outcome == "moved_to_free":
            moved += 1
        elif outcome == "upgraded":
            upgraded += 1
        else:
            deleted += 1
    sweep = ExpirySweep(moved, upgraded, deleted, failed)
    if moved or upgraded or deleted or failed:
        logger.info("Growth trials: %s", sweep)
    return sweep


def _close_expired(session: Session, trial: GrowthTrial, *, now: datetime) -> str:
    """End one expired trial and return its outcome. Does not commit."""
    tenant = (
        session.get(Tenant, trial.tenant_id, with_for_update=True)
        if trial.tenant_id is not None
        else None
    )
    if tenant is None or tenant.status == "deleted":
        outcome = "organization_deleted"
    elif tenant.on_growth_trial:
        move_trial_to_free(session, tenant)
        outcome = "moved_to_free"
    else:
        # The organization chose a plan (or an operator changed it) and the
        # link did not close the trial.
        outcome = "upgraded"
    trial.ended_at = now
    trial.outcome = outcome
    session.add(trial)
    session.flush()
    return outcome


def move_trial_to_free(session: Session, tenant: Tenant) -> None:
    """Put Free in force for an organization whose Growth trial ran out. Does not commit.

    Everything the organization made stays. ``start_free_plan`` writes Free's
    limits, so projects and people past them stay but new ones are refused.
    """
    tenant.trial_ends_at = None
    session.add(tenant)
    try:
        start_free_plan(session, tenant)
    except CreditGrantError:
        # Free is in force; only the AI credit, which the trial normally
        # carries over, was refused. The credit sweep grants it later.
        logger.warning(
            "Tenant %s moved to Free without its AI credit; it is retried", tenant.id, exc_info=True
        )
    logger.info("Growth trial for tenant %s ended; it is on Free now", tenant.id)


def run_growth_trial_expiry(session: Session) -> None:
    """Scheduled-task handler for ``expire_growth_trials``."""
    expire_growth_trials(session)


__all__ = [
    "EMAIL_HAD_TRIAL",
    "NOT_ON_FREE",
    "NO_VERIFIED_ADMIN",
    "ORGANIZATION_HAD_TRIAL",
    "ExpirySweep",
    "GrowthTrialRefused",
    "email_had_trial",
    "end_trial_on_upgrade",
    "expire_growth_trials",
    "move_trial_to_free",
    "run_growth_trial_expiry",
    "start_growth_trial",
    "trial_email_key",
]
