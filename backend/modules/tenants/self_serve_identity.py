"""A Google or Microsoft sign-in with no Lodge account becomes a Free organization.

The provider has already verified the person's email, so there is no
verification link: the callback records a signup row (with the terms version,
the idea, the starting use case, the chosen plan and the attribution the
landing page carried through the sign-in) and creates the organization in the same transaction.
The new admin is linked to the provider account and signs in with it from
then on.
"""

from __future__ import annotations

import secrets
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlmodel import Session, select

from backend.models.access.self_serve_signups import SelfServeSignup
from backend.modules.tenants.self_serve import (
    CURRENT_TERMS_VERSION,
    SelfServeSignupError,
    assert_self_serve_ready,
    hash_verification_token,
    normalize_email,
    normalize_idea,
    organization_name,
    report_signup_requested,
)
from backend.modules.tenants.self_serve_attribution import (
    SignupAttribution,
    attribution_fields,
    has_attribution,
)
from backend.modules.tenants.self_serve_plan_entry import PlanChoice
from backend.modules.tenants.self_serve_provision import (
    ProvisionedOrganization,
    provision_free_organization,
)

#: A row an email request left unfinished; the provider's verification completes it.
_UNFINISHED = frozenset({"pending", "verified"})


@dataclass(frozen=True)
class SignupContext:
    """What the landing page sent along with the sign-in, checked at authorize."""

    idea: str = ""
    starting_use_case: str | None = None
    posthog_distinct_id: str | None = None
    attribution: SignupAttribution | None = None
    #: The plan chosen on the pricing page; Free unless it named Starter or Growth.
    plan: PlanChoice = PlanChoice()


def _signup_row(
    session: Session, *, email: str, domain: str, display_name: str, context: SignupContext
) -> SelfServeSignup:
    from backend.modules.tenants.self_serve_use_cases import validate_use_case_choice

    now = datetime.now(timezone.utc)
    fields = {
        "display_name": display_name,
        "company": organization_name(display_name),
        "intended_workflow": normalize_idea(context.idea),
        "starting_use_case": validate_use_case_choice(session, context.starting_use_case),
        "terms_version": CURRENT_TERMS_VERSION,
        "terms_accepted_at": now,
        "plan": context.plan.plan,
        "billing_interval": context.plan.interval,
        "verified_at": now,
        "token_hash": hash_verification_token(secrets.token_urlsafe(32)),
        "expires_at": now,
        "status": "pending",
    }
    row = session.exec(
        select(SelfServeSignup).where(SelfServeSignup.email == email).with_for_update()
    ).first()
    if row is None:
        return SelfServeSignup(
            email=email,
            email_domain=domain,
            role="Not provided",
            team_size="unknown",
            country_code="ZZ",
            posthog_distinct_id=context.posthog_distinct_id,
            **fields,
            **attribution_fields(session, context.attribution, now=now),
        )
    if row.status not in _UNFINISHED:
        raise SelfServeSignupError("This email already finished a signup.")
    for key, value in fields.items():
        setattr(row, key, value)
    if not has_attribution(row):
        for key, value in attribution_fields(session, context.attribution, now=now).items():
            setattr(row, key, value)
    row.posthog_distinct_id = context.posthog_distinct_id or row.posthog_distinct_id
    return row


def provision_identity_signup(
    session: Session,
    *,
    provider: str,
    subject: str,
    verified_email: str,
    display_name: str,
    context: SignupContext,
) -> ProvisionedOrganization:
    """Create a Free organization whose admin is linked to the provider account. Does not commit.

    Raises ``SelfServeUnavailableError`` when this deployment cannot create
    self-serve organizations, and ``SelfServeSignupError`` when the email
    already finished a signup or the carried choices are no longer valid.
    """
    assert_self_serve_ready(session)
    email, domain = normalize_email(verified_email)
    name = display_name.strip() or email.split("@")[0]
    row = _signup_row(session, email=email, domain=domain, display_name=name, context=context)
    session.add(row)
    session.flush()
    report_signup_requested(session, row)
    return provision_free_organization(session, row, auth_provider=provider, external_id=subject)


__all__ = ["SignupContext", "provision_identity_signup"]
