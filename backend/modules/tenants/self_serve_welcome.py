"""The welcome email a new self-serve organization's admin gets once, whichever way they signed up.

Provisioning happens inside the request that signs the person in, so the email
is sent by a scheduled sweep instead: an email provider outage never fails a
signup, and the sweep retries until the provider accepts the message. An
organization on its cardless Growth trial is told the trial is on. One that
asked for the trial but is on Free, because its email already had a trial, is
told that instead. Otherwise Free and Starter get no plan talk. Managed
organizations an operator accepted get the password-setup email instead, so
the sweep skips them.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone

from sqlmodel import Session, col, select

from backend.models.access.self_serve_signups import SelfServeSignup
from backend.models.access.users import User
from backend.models.tenants.tenants import Tenant
from backend.modules.billing.growth_trial import email_had_trial
from backend.modules.tenants.self_serve import first_login_path
from backend.modules.tenants.self_serve_plan_entry import GROWTH, SIGNUP_PLANS, row_plan_choice

logger = logging.getLogger(__name__)


def deliver_welcome_emails(session: Session, *, limit: int = 50) -> int:
    """Email every newly provisioned self-serve organization's admin once. Commits."""
    from backend.modules.communications.email_sender import EmailDeliveryError
    from backend.modules.communications.onboarding_email import send_self_serve_welcome_email

    rows = session.exec(
        select(SelfServeSignup)
        .where(
            SelfServeSignup.status == "provisioned",
            col(SelfServeSignup.plan).in_(SIGNUP_PLANS),
            col(SelfServeSignup.accepted_at).is_(None),
            col(SelfServeSignup.welcome_email_sent_at).is_(None),
        )
        .order_by(col(SelfServeSignup.updated_at))
        .limit(limit)
        .with_for_update(skip_locked=True)
    ).all()
    sent = 0
    now = datetime.now(timezone.utc)
    for row in rows:
        user = session.get(User, row.user_id) if row.user_id else None
        if user is None or row.project_id is None or user.tenant_id is None:
            # The organization or its admin was deleted before the email went out.
            logger.info("Signup %s has no organization to welcome; skipped", row.id)
            row.welcome_email_sent_at = now
            session.add(row)
            continue
        tenant = session.get(Tenant, user.tenant_id)
        on_trial = tenant is not None and tenant.on_growth_trial
        try:
            delivered = send_self_serve_welcome_email(
                session,
                tenant_id=user.tenant_id,
                email=user.email,
                display_name=user.display_name or user.email,
                path=first_login_path(row.project_id, starting_use_case=row.starting_use_case),
                growth_trial=on_trial,
                trial_already_used=not on_trial and _trial_refused(session, row, user),
            )
        except EmailDeliveryError:
            logger.exception("Welcome email for signup %s failed; retried next sweep", row.id)
            # Rotate it behind the others, so failing rows never starve them.
            row.updated_at = now
            session.add(row)
            continue
        if not delivered:
            logger.error("Welcome email for signup %s has no configured sender", row.id)
            row.updated_at = now
            session.add(row)
            continue
        row.welcome_email_sent_at = now
        session.add(row)
        sent += 1
    session.commit()
    return sent


def _trial_refused(session: Session, row: SelfServeSignup, user: User) -> bool:
    """Whether the person asked for the Growth trial and their email already had one.

    The signup page offers the trial before it can know; this is where the
    person learns, in their own inbox, why they are on Free.
    """
    if row_plan_choice(row).plan != GROWTH or user.tenant_id is None:
        return False
    return email_had_trial(session, user.email, other_than=user.tenant_id)


def run_scheduled_welcome_emails(session: Session) -> dict[str, int]:
    return {"sent": deliver_welcome_emails(session)}


__all__ = ["deliver_welcome_emails", "run_scheduled_welcome_emails"]
