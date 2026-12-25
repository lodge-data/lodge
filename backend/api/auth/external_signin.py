"""The legs Sign in with Google and Sign in with Microsoft share.

* ``remember_signin_context`` keeps what the login or signup page sent (the
  return path, the intent, the idea, the starting use case, the plan chosen
  on the pricing page and first-touch attribution) across the provider round
  trip. The idea can be thousands of
  characters, more than a signed session cookie holds, so it waits in Redis
  under a random key for the length of a sign-in.
* ``complete_external_signin`` resolves the account, or creates a Free
  organization for a verified person with no account when self-serve signup is
  enabled, audits the outcome and issues the session tokens.
  A new organization whose person chose Starter is then sent to Starter's
  Stripe Checkout, which returns to the organization's first page.
* ``signed_in_redirect`` sets the same session cookies a password sign-in sets.

The ``reauth`` intent is a signed-in person who signs in only with Google or
Microsoft confirming it is them before a sensitive change, such as their login
email. It must come back as the same account that started it, never creates an
organization or a session, and returns to account settings with a short-lived
proof in the fragment (``backend.core.auth.reauth``).
"""

from __future__ import annotations

import logging
import secrets
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode

from fastapi import HTTPException, Request, status
from fastapi.responses import RedirectResponse
from sqlmodel import Session

from backend.api.auth.dependencies import _set_auth_cookies
from backend.api.connectors.oauth_responses import _is_safe_relative_path
from backend.api.deps import get_session
from backend.api.oauth.config import public_origin
from backend.config import settings
from backend.core.auth import tokens
from backend.core.auth.base import AuthToken, AuthUser
from backend.core.auth.external_accounts import NO_ACCOUNT, ExternalSignInError
from backend.core.auth.reauth import issue_reauth_token
from backend.core.clients import redis as redis_clients
from backend.core.clients.fixed_window import count_in_window
from backend.core.ops.audit_log import record_auth_failure, record_event
from backend.models.access.users import User
from backend.modules.tenants.self_serve import (
    SelfServeSignupError,
    SelfServeUnavailableError,
    normalize_idea,
)
from backend.modules.tenants.self_serve_attribution import lenient_attribution
from backend.modules.tenants.self_serve_identity import SignupContext, provision_identity_signup
from backend.modules.tenants.self_serve_plan_entry import open_starter_checkout, plan_choice
from backend.modules.tenants.self_serve_provision import ProvisionedOrganization
from backend.modules.tenants.self_serve_use_cases import validate_use_case_choice

logger = logging.getLogger(__name__)

INTENTS = frozenset({"signin", "signup", "reauth"})
_ATTRIBUTION_PARAMS = ("ref", "utm_source", "utm_medium", "utm_campaign")
#: Long enough to finish a provider sign-in, short enough that a stale tab carries nothing.
_CONTEXT_LIFETIME_SECONDS = 15 * 60
_IDEA_KEY = "lodge:signin-idea:{}"
#: Where a re-authentication always returns, whatever ``next`` asked for.
_REAUTH_LANDING = "/settings/account"
_USE_CASE_MAX_LENGTH = 64


@dataclass(frozen=True)
class ExternalIdentity:
    """A person a personal sign-in provider authenticated."""

    provider: str
    subject: str
    #: The email claim as given, for the audit trail only.
    email: str | None
    #: Set only when the provider vouches for the address.
    verified_email: str | None
    display_name: str


@dataclass(frozen=True)
class SignInContext:
    next_path: str = "/"
    intent: str = "signin"
    signup: SignupContext = SignupContext()
    #: For ``reauth``: the signed-in account that asked, which must come back.
    reauth_user_id: str | None = None


@dataclass(frozen=True)
class SignedIn:
    #: None for a re-authentication, which keeps the session the browser has.
    token: AuthToken | None
    #: The page to land on: a new organization's first page, else the requested path.
    landing_path: str
    #: Starter's Stripe Checkout page, opened before landing when the person chose Starter.
    checkout_url: str | None = None


def _over_limit(identifier: str, *, limit: int, window_seconds: int) -> bool:
    """Count one request in the self-serve signup windows the email form also
    counts in. Raises when the count cannot be kept: the caller fails closed."""
    (count,) = count_in_window("self-serve", [identifier], window_seconds=window_seconds).counts
    return int(count) > limit


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def _uuid_or_none(value: str | None) -> str | None:
    try:
        return str(uuid.UUID(value)) if value else None
    except ValueError:
        return None


def _store_idea(idea: str) -> str:
    key = secrets.token_urlsafe(24)
    try:
        redis_clients.get_redis().set(
            _IDEA_KEY.format(key), idea.encode(), ex=_CONTEXT_LIFETIME_SECONDS
        )
    except Exception as exc:
        logger.exception("The signup idea could not be kept for the sign-in")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Sign-in is temporarily unavailable. Try again shortly.",
        ) from exc
    return key


def _take_idea(key: object) -> str:
    if not isinstance(key, str) or not key:
        return ""
    try:
        raw = redis_clients.get_redis().getdel(_IDEA_KEY.format(key))
    except Exception:
        # The account still gets created; only the opening chat message is lost.
        logger.exception("The signup idea kept for this sign-in could not be read")
        return ""
    return raw.decode() if isinstance(raw, bytes) else (raw or "")


def _offered_use_case(value: str | None) -> str | None:
    """The starting use case when this deployment offers it, checked like the email form does."""
    chosen = (value or "").strip()
    if not chosen:
        return None
    if len(chosen) > _USE_CASE_MAX_LENGTH:
        raise HTTPException(status_code=400, detail="Invalid starting use case")
    with get_session() as session:
        try:
            return validate_use_case_choice(session, chosen)
        except SelfServeSignupError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc


async def reauth_requester(request: Request) -> str | None:
    """The signed-in account a ``reauth`` authorize request comes from, else None.

    A re-authentication proves the person in this browser is still the
    account's owner, so it starts only from a live Lodge session.
    """
    if request.query_params.get("intent") != "reauth":
        return None
    token = request.cookies.get("access_token")
    caller = await tokens.validate_access_token(token) if token else None
    if caller is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Sign in to Lodge first, then confirm it is you.",
        )
    return caller.user_id


def remember_signin_context(
    request: Request, session_key: str, reauth_user_id: str | None = None
) -> None:
    """Validate the authorize query and keep it in the browser session for the callback.

    ``reauth_user_id`` comes from :func:`reauth_requester` and is required for
    the ``reauth`` intent.
    """
    try:
        limited = _over_limit(
            f"external-authorize-ip:{_client_ip(request)}",
            limit=settings.self_serve_external_authorize_requests_per_hour_ip,
            window_seconds=3600,
        )
    except Exception as exc:
        logger.exception("The sign-in start limit could not be checked")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Sign-in is temporarily unavailable. Try again shortly.",
        ) from exc
    if limited:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many sign-in attempts. Try again later.",
            headers={"Retry-After": "3600"},
        )
    params = request.query_params
    next_path = params.get("next", "/")
    if not _is_safe_relative_path(next_path):
        raise HTTPException(status_code=400, detail="Invalid return path")
    intent = params.get("intent", "signin")
    if intent not in INTENTS:
        raise HTTPException(status_code=400, detail="Invalid intent")
    if intent == "reauth" and not reauth_user_id:
        raise HTTPException(status_code=401, detail="Sign in to Lodge first.")
    try:
        idea = normalize_idea(params.get("idea"))
    except SelfServeSignupError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    use_case = _offered_use_case(params.get("use_case"))
    choice = plan_choice(params.get("plan"), params.get("interval"))
    attribution = lenient_attribution(
        {name: params[name] for name in _ATTRIBUTION_PARAMS if name in params}
    )
    request.session[session_key] = {
        "next": next_path,
        "intent": intent,
        "idea_key": _store_idea(idea) if idea else None,
        "use_case": use_case,
        "plan": choice.plan,
        "interval": choice.interval,
        "posthog_distinct_id": _uuid_or_none(params.get("posthog_distinct_id")),
        "attribution": attribution.model_dump(mode="json") if attribution else None,
        "reauth_user_id": reauth_user_id if intent == "reauth" else None,
        "started_at": int(time.time()),
    }


def pop_signin_context(request: Request, session_key: str) -> SignInContext:
    """The context ``remember_signin_context`` kept, or plain sign-in defaults."""
    raw: Any = request.session.pop(session_key, None)
    started = raw.get("started_at") if isinstance(raw, dict) else None
    if not isinstance(started, int) or time.time() - started > _CONTEXT_LIFETIME_SECONDS:
        return SignInContext()
    next_path = raw.get("next")
    if not isinstance(next_path, str) or not _is_safe_relative_path(next_path):
        next_path = "/"
    intent = raw.get("intent") if raw.get("intent") in INTENTS else "signin"
    attribution = raw.get("attribution")
    reauth_user_id = raw.get("reauth_user_id")
    return SignInContext(
        next_path=next_path,
        intent=intent,
        reauth_user_id=reauth_user_id if isinstance(reauth_user_id, str) else None,
        signup=SignupContext(
            idea=_take_idea(raw.get("idea_key")),
            starting_use_case=raw.get("use_case") if isinstance(raw.get("use_case"), str) else None,
            plan=plan_choice(raw.get("plan"), raw.get("interval")),
            posthog_distinct_id=_uuid_or_none(raw.get("posthog_distinct_id")),
            attribution=lenient_attribution(attribution) if isinstance(attribution, dict) else None,
        ),
    )


def _create_free_organization(
    session: Session,
    identity: ExternalIdentity,
    signup: SignupContext,
    refused: type[ExternalSignInError],
    *,
    ip: str,
) -> ProvisionedOrganization:
    """A Free organization for a person the provider verified and Lodge does not know.

    New organizations from one IP share the email form's hourly limit, so
    provider accounts made in bulk cannot farm organizations and their
    allowances.
    """
    if not settings.self_serve_enabled or identity.verified_email is None:
        raise refused(NO_ACCOUNT, "No Lodge account, and this deployment does not offer signup.")
    try:
        limited = _over_limit(
            f"ip:{ip}",
            limit=settings.self_serve_signup_requests_per_hour_ip,
            window_seconds=3600,
        )
    except Exception as exc:
        logger.exception("The signup limit could not be checked for %s", identity.provider)
        raise refused("signup_unavailable", "The signup limit could not be checked.") from exc
    if limited:
        raise refused("signup_rate_limited", "Too many new organizations from this address.")
    try:
        return provision_identity_signup(
            session,
            provider=identity.provider,
            subject=identity.subject,
            verified_email=identity.verified_email,
            display_name=identity.display_name,
            context=signup,
        )
    except SelfServeUnavailableError as exc:
        logger.error("Self-serve signup through %s is unavailable: %s", identity.provider, exc)
        raise refused("signup_unavailable", str(exc)) from exc
    except SelfServeSignupError as exc:
        raise refused("signup_refused", str(exc)) from exc


def _actor(user: User) -> AuthUser:
    return AuthUser(
        user_id=str(user.id),
        email=user.email,
        display_name=user.display_name,
        is_admin=user.is_admin,
        tenant_id=user.tenant_id,
    )


def complete_external_signin(
    identity: ExternalIdentity,
    context: SignInContext,
    request: Request,
    *,
    resolve: Callable[[Session], tuple[User, bool]],
    refused: type[ExternalSignInError],
) -> SignedIn:
    """Resolve (or create) and commit the account, audit the sign-in, and issue the tokens.

    A ``reauth`` resolves the account the same way but issues no tokens: it
    must resolve to the account that asked, and it returns a proof instead.
    """
    ip = request.client.host if request.client else None
    agent = request.headers.get("user-agent")
    provider = identity.provider
    with get_session() as session:
        created: ProvisionedOrganization | None = None
        try:
            try:
                user, linked_now = resolve(session)
            except ExternalSignInError as exc:
                if exc.code != NO_ACCOUNT or context.intent == "reauth":
                    raise
                created = _create_free_organization(
                    session, identity, context.signup, refused, ip=_client_ip(request)
                )
                user, linked_now = created.user, False
            if context.intent == "reauth" and str(user.id) != context.reauth_user_id:
                raise refused(
                    "reauth_mismatch", "The provider account is not the one signed in here."
                )
        except ExternalSignInError as exc:
            session.rollback()
            record_auth_failure(
                session=session,
                event_type=f"auth.{provider}.rejected",
                actor_email=identity.email or identity.subject,
                reason=exc.code,
                ip_address=ip,
                user_agent=agent,
                extra_details={f"{provider}_subject": identity.subject, "intent": context.intent},
            )
            raise
        except Exception:
            # Nothing of a half-made account or organization may outlive the request.
            session.rollback()
            raise
        session.commit()
        actor = _actor(user)
        if created is not None:
            record_event(
                session=session,
                event_type=f"auth.{provider}.signup",
                actor=actor,
                target_type="tenant",
                target_id=str(created.tenant.id),
                ip_address=ip,
                user_agent=agent,
                details={f"{provider}_subject": identity.subject, "plan": created.tenant.plan},
            )
        if linked_now:
            record_event(
                session=session,
                event_type=f"auth.{provider}.linked",
                actor=actor,
                target_type="user",
                target_id=actor.user_id,
                ip_address=ip,
                user_agent=agent,
                details={f"{provider}_subject": identity.subject},
            )
        if context.intent == "reauth":
            record_event(
                session=session,
                event_type=f"auth.{provider}.reauth",
                actor=actor,
                target_type="user",
                target_id=actor.user_id,
                ip_address=ip,
                user_agent=agent,
                details={f"{provider}_subject": identity.subject},
            )
            proof = issue_reauth_token(user, provider)
            return SignedIn(token=None, landing_path=f"{_REAUTH_LANDING}#reauth={proof}")
        record_event(
            session=session,
            event_type="login.success",
            actor=actor,
            ip_address=ip,
            user_agent=agent,
            details={"method": provider, "intent": context.intent},
        )
        token_pair = tokens.issue_token_pair(user)
        if created is None:
            return SignedIn(token=token_pair, landing_path=context.next_path)
        checkout_url = None
        if created.starter_interval is not None:
            checkout_url = open_starter_checkout(
                session,
                tenant_id=created.tenant.id,
                signup_id=created.signup_id,
                interval=created.starter_interval,
                return_path=created.landing_path,
            )
        return SignedIn(
            token=token_pair, landing_path=created.landing_path, checkout_url=checkout_url
        )


def login_refusal_redirect(provider: str, code: str, intent: str = "signin") -> RedirectResponse:
    """Back to sign-in with the reason, or to account settings for a re-authentication."""
    if intent == "reauth":
        query = urlencode({"reauth_error": f"{provider}_{code}"})
        return RedirectResponse(url=f"{public_origin()}{_REAUTH_LANDING}?{query}", status_code=302)
    query = urlencode({"signin_error": f"{provider}_{code}"})
    return RedirectResponse(url=f"{public_origin()}/login?{query}", status_code=302)


def signed_in_redirect(signed_in: SignedIn, request: Request) -> RedirectResponse:
    url = signed_in.checkout_url or f"{public_origin()}{signed_in.landing_path}"
    redirect = RedirectResponse(url=url, status_code=302)
    if signed_in.token is not None:
        _set_auth_cookies(redirect, signed_in.token, request)
    return redirect


__all__ = [
    "ExternalIdentity",
    "SignInContext",
    "SignedIn",
    "complete_external_signin",
    "login_refusal_redirect",
    "pop_signin_context",
    "reauth_requester",
    "remember_signin_context",
    "signed_in_redirect",
]
