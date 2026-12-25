"""Unauthenticated self-serve signup: email request, verification page, providers list.

The email flow is: ``POST /signup`` stores the request (with the plan chosen
on the pricing page) and emails a verification link. ``GET /verify`` shows a
"Choose a password" page (email scanners follow GETs, so it has no side
effect). ``POST /verify`` consumes the link, creates the organization (Free,
or a Growth trial when Growth was chosen), sets the password, signs the
person in with the same session cookies every sign-in sets, and sends them to
their first page: the first chat when they described what they want to
build. A person who chose Starter goes to Starter's Stripe Checkout first,
which returns them to that same page.

``GET /providers`` tells the signup page which "Continue with" buttons work
here. The Google and Microsoft sign-ins themselves live in ``api.auth``.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from fastapi import APIRouter, HTTPException, Query, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import FormData

from backend.api.auth.dependencies import _set_auth_cookies
from backend.api.deps import get_session
from backend.api.self_serve_models import (
    ProvidersRead,
    SignupRequest,
    SignupResponse,
    UseCaseRead,
)
from backend.api.self_serve_pages import choose_password_page, link_problem_page, unavailable_page
from backend.config import settings
from backend.core.auth import tokens
from backend.core.auth.base import AuthToken
from backend.core.auth.google.signin import google_signin_enabled
from backend.core.auth.microsoft.signin import microsoft_signin_enabled
from backend.core.clients.fixed_window import count_in_window
from backend.core.ops.audit_log import record_event
from backend.modules.communications.onboarding_email import send_self_serve_verification_email
from backend.modules.tenants.self_serve import (
    SelfServeSignupError,
    SelfServeUnavailableError,
    create_or_refresh_signup,
    pending_signup_for_token,
)
from backend.modules.tenants.self_serve_plan_entry import open_starter_checkout
from backend.modules.tenants.self_serve_provision import complete_email_signup
from backend.modules.tenants.self_serve_use_cases import list_use_cases

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/self-serve", tags=["self-serve"])
_GENERIC_RESPONSE = "Check your email for a verification link."
_INVALID_LINK = "It may have expired or already been used."


def _rate_limit(identifier: str, *, limit: int, window_seconds: int) -> None:
    """Fail-closed fixed-window limit for a public provisioning precursor."""
    try:
        (count,) = count_in_window("self-serve", [identifier], window_seconds=window_seconds).counts
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Signup is temporarily unavailable. Try again shortly.",
        ) from exc
    if int(count) > limit:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many signup requests. Try again later.",
            headers={"Retry-After": str(window_seconds)},
        )


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


@router.get("/use-cases", response_model=list[UseCaseRead])
def list_starting_use_cases(request: Request) -> list[UseCaseRead]:
    """The starting use cases this deployment offers at signup, with their labels."""
    _rate_limit(
        f"use-cases-ip:{_client_ip(request)}",
        limit=settings.self_serve_use_case_list_requests_per_hour_ip,
        window_seconds=3600,
    )
    with get_session() as session:
        return [UseCaseRead(**item) for item in list_use_cases(session)]


@router.get("/providers", response_model=ProvidersRead)
def list_signup_providers() -> ProvidersRead:
    """Which "Continue with" buttons the signup page should show on this deployment."""
    enabled = settings.self_serve_enabled
    return ProvidersRead(
        google=enabled and google_signin_enabled(),
        microsoft=enabled and microsoft_signin_enabled(),
    )


@router.post("/signup", response_model=SignupResponse, status_code=status.HTTP_202_ACCEPTED)
def request_signup(body: SignupRequest, request: Request) -> SignupResponse:
    if body.website:
        return SignupResponse(message=_GENERIC_RESPONSE)
    _rate_limit(
        f"ip:{_client_ip(request)}",
        limit=settings.self_serve_signup_requests_per_hour_ip,
        window_seconds=3600,
    )
    _rate_limit(
        f"email:{body.email.strip().lower()}",
        limit=settings.self_serve_signup_requests_per_day_email,
        window_seconds=86400,
    )

    with get_session() as session:
        try:
            row, token = create_or_refresh_signup(
                session,
                email=body.email,
                display_name=body.display_name,
                intended_workflow=body.intended_workflow,
                terms_version=body.terms_version,
                referral_source=body.referral_source,
                starting_use_case=body.starting_use_case,
                posthog_distinct_id=body.posthog_distinct_id,
                attribution=body.attribution,
                plan=body.plan,
                interval=body.interval,
            )
        except SelfServeUnavailableError as exc:
            logger.error("Signup unavailable: %s", exc)
            raise HTTPException(
                status_code=503,
                detail="Signup is temporarily unavailable.",
            ) from exc
        except SelfServeSignupError as exc:
            if str(exc).startswith("If this email can sign up"):
                return SignupResponse(message=_GENERIC_RESPONSE)
            raise HTTPException(status_code=422, detail=str(exc)) from exc

        try:
            send_self_serve_verification_email(
                session,
                email=row.email,
                locale=request.headers.get("accept-language", "").split(",")[0].split(";")[0],
                token=token,
                expires_at=row.expires_at,
            )
        except Exception as exc:
            raise HTTPException(
                status_code=503,
                detail="Verification email could not be sent. Try again shortly.",
            ) from exc
    return SignupResponse(message=_GENERIC_RESPONSE)


@router.get("/verify", response_class=HTMLResponse)
def confirm_signup(token: str = Query(min_length=20, max_length=256)) -> HTMLResponse:
    """The "Choose a password" page. Showing it consumes nothing."""
    with get_session() as session:
        row = pending_signup_for_token(session, token)
        if row is None:
            return link_problem_page(_INVALID_LINK)
        return choose_password_page(
            token=token,
            email=row.email,
            needs_name=not row.display_name.strip(),
            idea=row.intended_workflow,
        )


@dataclass(frozen=True)
class _Verified:
    token: AuthToken
    #: The first page in the app, or Starter's Stripe Checkout page.
    redirect_url: str


def _complete(
    token: str, password: str, display_name: str | None, request: Request
) -> _Verified | HTMLResponse:
    """Create the organization and the session, or the page that says why not."""
    with get_session() as session:
        row = pending_signup_for_token(session, token)
        if row is None:
            return link_problem_page(_INVALID_LINK)
        email, needs_name, idea = row.email, not row.display_name.strip(), row.intended_workflow
        try:
            provisioned = complete_email_signup(
                session, token=token, password=password, display_name=display_name
            )
        except SelfServeUnavailableError as exc:
            session.rollback()
            logger.error("Email signup could not create the organization: %s", exc)
            return unavailable_page()
        except SelfServeSignupError as exc:
            session.rollback()
            return choose_password_page(
                token=token,
                email=email,
                needs_name=needs_name,
                idea=idea,
                error=str(exc),
                status_code=422,
            )
        except Exception:
            # Nothing of the half-made organization may outlive the request.
            # The link stays usable for another try.
            session.rollback()
            raise
        user = provisioned.user
        record_event(
            session=session,
            event_type="login.success",
            actor_email=user.email,
            target_type="user",
            target_id=str(user.id),
            ip_address=_client_ip(request),
            user_agent=request.headers.get("user-agent"),
            details={"method": "self_serve_signup", "tenant_id": str(provisioned.tenant.id)},
        )
        token_pair = tokens.issue_token_pair(user)
        checkout_url = None
        if provisioned.starter_interval is not None:
            checkout_url = open_starter_checkout(
                session,
                tenant_id=provisioned.tenant.id,
                signup_id=provisioned.signup_id,
                interval=provisioned.starter_interval,
                return_path=provisioned.landing_path,
            )
        return _Verified(token=token_pair, redirect_url=checkout_url or provisioned.landing_path)


def _form_text(form: FormData, name: str) -> str:
    value = form.get(name)
    return value if isinstance(value, str) else ""


@router.post("/verify")
async def verify_signup(
    request: Request,
    token: str = Query(min_length=20, max_length=256),
) -> Response:
    """Consume the verification link: password, organization, session, first page."""
    _rate_limit(
        f"verify-ip:{_client_ip(request)}",
        limit=settings.self_serve_signup_requests_per_hour_ip * 4,
        window_seconds=3600,
    )
    form = await request.form(max_files=0, max_fields=4)
    password = _form_text(form, "password")
    display_name = _form_text(form, "display_name") or None
    outcome = await run_in_threadpool(lambda: _complete(token, password, display_name, request))
    if isinstance(outcome, HTMLResponse):
        return outcome
    response = RedirectResponse(url=outcome.redirect_url, status_code=status.HTTP_303_SEE_OTHER)
    _set_auth_cookies(response, outcome.token, request)
    return response


__all__ = [
    "SignupRequest",
    "SignupResponse",
    "confirm_signup",
    "list_signup_providers",
    "list_starting_use_cases",
    "request_signup",
    "router",
    "verify_signup",
]
