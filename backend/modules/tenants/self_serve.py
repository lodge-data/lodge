"""Public self-serve signup: the email request, its readiness checks, and where people land.

Every self-serve organization starts on the permanent Free plan. A person
signs up with Google, Microsoft, or an email address. An email request is
stored here and verified by a single-use link; opening it asks for a password
and creates the organization right away (``self_serve_provision``). A Google
or Microsoft sign-in with no Lodge account creates the organization in the
same callback (``self_serve_identity``). An operator can still accept a
verified legacy request as a managed organization (``self_serve_managed``).
"""

from __future__ import annotations

import hashlib
import re
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlsplit

from sqlmodel import Session, select

from backend.config import settings
from backend.core.auth.external_accounts import user_with_email
from backend.models.access.self_serve_signups import SelfServeSignup
from backend.modules.analytics import events as analytics_events
from backend.modules.analytics import referral_events
from backend.modules.tenants.self_serve_attribution import (
    SignupAttribution,
    attribution_fields,
    has_attribution,
)

CURRENT_TERMS_VERSION = "2026-12-13"
#: What someone wants to build, when given: long enough to act on, short
#: enough to be the first chat message.
IDEA_MIN_LENGTH = 20
IDEA_MAX_LENGTH = 3900
# The dot is the first one that can end the domain's first label, so a long run
# of dots has one reading and matching stays linear.
_EMAIL_RE = re.compile(r"[^\s@]+@([^\s@][^\s@.]*\.[^\s@]+)")
_GENERIC_REFUSAL = "If this email can sign up, a verification message will arrive."
#: Statuses a new email request may restart from. ``verified`` is a request an
#: operator never accepted; the person can now finish it on their own.
_RESTARTABLE = frozenset({"pending", "verified"})


class SelfServeSignupError(ValueError):
    pass


class SelfServeUnavailableError(RuntimeError):
    pass


def hash_verification_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def normalize_email(email: str) -> tuple[str, str]:
    """The lowercased email and its IDNA domain. Any email domain is accepted."""
    normalized_email = email.strip().lower()
    match = _EMAIL_RE.fullmatch(normalized_email)
    if match is None:
        raise SelfServeSignupError("Enter a valid email address.")
    try:
        domain = match.group(1).rstrip(".").encode("idna").decode("ascii")
    except UnicodeError as exc:
        raise SelfServeSignupError("Enter a valid email address.") from exc
    return normalized_email, domain


def normalize_idea(idea: str | None) -> str:
    """What the person wants to build, stripped, or ``""`` when they gave nothing."""
    text = (idea or "").strip()
    if not text:
        return ""
    if len(text) < IDEA_MIN_LENGTH:
        raise SelfServeSignupError(
            f"Describe what you want to build in at least {IDEA_MIN_LENGTH} characters."
        )
    if len(text) > IDEA_MAX_LENGTH:
        raise SelfServeSignupError(
            f"Describe what you want to build in at most {IDEA_MAX_LENGTH} characters."
        )
    return text


def organization_name(display_name: str) -> str:
    return f"{display_name.strip()}'s organization"


def assert_provisioning_ready() -> None:
    """What any self-serve organization needs, Free or managed."""
    if not settings.self_serve_enabled:
        raise SelfServeUnavailableError("Self-serve signup is not enabled.")
    if not settings.metering_enabled:
        raise SelfServeUnavailableError("Self-serve signup requires usage metering.")
    if not settings.object_storage_tenant_scoped:
        raise SelfServeUnavailableError("Self-serve signup requires tenant-scoped object storage.")
    if not settings.platform_email_api_key or not settings.platform_email_from_address:
        raise SelfServeUnavailableError("Self-serve signup requires platform email delivery.")
    if not (settings.frontend_url or "").strip():
        raise SelfServeUnavailableError("Self-serve signup requires LODGE_FRONTEND_URL.")


def check_signup_origin() -> None:
    if not settings.self_serve_enabled:
        return
    parsed = urlsplit(settings.self_serve_signup_public_url)
    origin = f"{parsed.scheme}://{parsed.netloc}"
    if origin != settings.frontend_url.rstrip("/") and origin not in settings.cors_origins:
        raise SelfServeUnavailableError(f"LODGE_CORS_ORIGINS must include {origin} for signup.")


def assert_self_serve_ready(session: Session) -> None:
    """A Free organization also needs the realtime service token, because the
    Free plan limits collaboration connections and those limits refuse to save
    without it, and the included AI model its monthly credits pay for."""
    assert_provisioning_ready()
    if not settings.realtime_service_token:
        raise SelfServeUnavailableError("Self-serve signup requires LODGE_REALTIME_SERVICE_TOKEN.")
    check_signup_origin()
    from backend.modules.tenants.self_serve_credits import check_signup_credits

    try:
        check_signup_credits(session)
    except ValueError as exc:
        raise SelfServeUnavailableError(f"Self-serve AI credits unavailable: {exc}") from exc


def create_or_refresh_signup(
    session: Session,
    *,
    email: str,
    display_name: str | None,
    intended_workflow: str | None,
    terms_version: str,
    referral_source: str | None = None,
    starting_use_case: str | None = None,
    posthog_distinct_id: str | None = None,
    attribution: SignupAttribution | None = None,
    plan: str | None = None,
    interval: str | None = None,
) -> tuple[SelfServeSignup, str]:
    """Store or refresh an email request and return it with a new verification token.

    Commits. Refuses an email that already has an account or a finished
    signup with the same generic message the route shows for success, so the
    form never reveals who has an account. ``plan`` and ``interval`` are the
    pricing page's choice, read leniently (``self_serve_plan_entry``).
    """
    from backend.modules.tenants.self_serve_plan_entry import plan_choice
    from backend.modules.tenants.self_serve_use_cases import validate_use_case_choice

    assert_self_serve_ready(session)
    if terms_version != CURRENT_TERMS_VERSION:
        raise SelfServeSignupError("Refresh the signup page to see the current Terms of Service.")
    normalized_email, domain = normalize_email(email)
    name = (display_name or "").strip()
    choice = plan_choice(plan, interval)
    fields: dict[str, Any] = {
        "display_name": name,
        "company": organization_name(name) if name else "",
        "intended_workflow": normalize_idea(intended_workflow),
        "referral_source": (referral_source or "").strip() or None,
        "starting_use_case": validate_use_case_choice(session, starting_use_case),
        "terms_version": CURRENT_TERMS_VERSION,
        "plan": choice.plan,
        "billing_interval": choice.interval,
    }
    if user_with_email(session, normalized_email) is not None:
        raise SelfServeSignupError(_GENERIC_REFUSAL)

    now = datetime.now(timezone.utc)
    token = secrets.token_urlsafe(32)
    row = session.exec(
        select(SelfServeSignup).where(SelfServeSignup.email == normalized_email).with_for_update()
    ).first()
    if row is None:
        row = SelfServeSignup(
            email=normalized_email,
            email_domain=domain,
            role="Not provided",
            team_size="unknown",
            country_code="ZZ",
            posthog_distinct_id=posthog_distinct_id,
            **fields,
            **attribution_fields(session, attribution, now=now),
        )
    elif row.status in _RESTARTABLE:
        for key, value in fields.items():
            setattr(row, key, value)
        # Attribution is first touch: a resubmission keeps what the first request brought.
        if not has_attribution(row):
            for key, value in attribution_fields(session, attribution, now=now).items():
                setattr(row, key, value)
        row.posthog_distinct_id = posthog_distinct_id or row.posthog_distinct_id
        row.status = "pending"
        row.verified_at = None
    else:
        raise SelfServeSignupError(_GENERIC_REFUSAL)
    row.terms_accepted_at = now
    row.token_hash = hash_verification_token(token)
    row.expires_at = now + timedelta(hours=settings.self_serve_signup_token_ttl_hours)
    session.add(row)
    report_signup_requested(session, row)
    session.commit()
    session.refresh(row)
    return row, token


def report_signup_requested(session: Session, row: SelfServeSignup) -> None:
    """Queue the funnel's first events for after the caller commits."""
    analytics_events.signup_requested(
        signup_id=row.id,
        anonymous_id=row.posthog_distinct_id,
        starting_use_case=row.starting_use_case,
        session=session,
    )
    if has_attribution(row):
        referral_events.referral_signup_requested(
            signup_id=row.id,
            anonymous_id=row.posthog_distinct_id,
            referral_status=row.referral_status or "none",
            referral_tenant_id=row.referral_tenant_id,
            referral_app_workspace_id=row.referral_app_workspace_id,
            utm_source=row.utm_source,
            utm_medium=row.utm_medium,
            utm_campaign=row.utm_campaign,
            session=session,
        )


def pending_signup_for_token(session: Session, token: str) -> SelfServeSignup | None:
    """The unexpired, unused email request a verification link names, without consuming it."""
    return session.exec(
        select(SelfServeSignup).where(
            SelfServeSignup.token_hash == hash_verification_token(token),
            SelfServeSignup.status == "pending",
            SelfServeSignup.expires_at > datetime.now(timezone.utc),
        )
    ).first()


def first_login_path(
    project_id: uuid.UUID,
    *,
    starting_use_case: str | None,
    conversation_id: uuid.UUID | None = None,
) -> str:
    """Where a new organization's admin lands.

    With the idea they gave at signup: that first chat, where the agent
    starts on it. Without one and without a starting use case:
    guided setup, which takes them from a goal to a built app. With a
    starting use case: the project's workspace, where the copied app appears.
    Offering other apps there would invite an install into the project the
    use case is being copied into, and a copy never merges into existing work.
    """
    if conversation_id is not None:
        return f"/projects/{project_id}/research?conversation={conversation_id}"
    if starting_use_case:
        return f"/projects/{project_id}/workspace"
    return f"/projects/{project_id}/welcome"


__all__ = [
    "CURRENT_TERMS_VERSION",
    "IDEA_MAX_LENGTH",
    "IDEA_MIN_LENGTH",
    "SelfServeSignupError",
    "SelfServeUnavailableError",
    "assert_provisioning_ready",
    "assert_self_serve_ready",
    "check_signup_origin",
    "create_or_refresh_signup",
    "first_login_path",
    "hash_verification_token",
    "normalize_email",
    "normalize_idea",
    "organization_name",
    "pending_signup_for_token",
    "report_signup_requested",
]
