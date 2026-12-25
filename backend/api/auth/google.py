"""Sign in with Google.

GET /auth/google/authorize  -- start the sign-in at Google
GET /auth/google/callback   -- finish it, set the session cookies, return to the app

``authorize`` takes ``next`` (the in-app return path) and, from the signup
page, ``intent``, ``idea``, ``use_case``, ``plan``, ``interval``, ``ref``, ``utm_*`` and
``posthog_distinct_id``. A person with no Lodge account gets a new Free
organization when self-serve signup is enabled, and lands on its first page.
Refusals return to ``/login?signin_error=google_<code>``. With ``intent=reauth`` a signed-in
person confirms it is them: no session is issued, and the result returns to account
settings (``backend.api.auth.external_signin``).

Offered on Lodge hosts only, like Sign in with Microsoft: on an organization's
custom domain the session cookie must come from that domain.
"""

from __future__ import annotations

import asyncio
import logging

from fastapi import APIRouter, HTTPException, Request, status
from fastapi.responses import RedirectResponse

from backend.api.auth.external_signin import (
    ExternalIdentity,
    SignedIn,
    SignInContext,
    complete_external_signin,
    login_refusal_redirect,
    pop_signin_context,
    reauth_requester,
    remember_signin_context,
    signed_in_redirect,
)
from backend.api.oauth.config import public_origin
from backend.core.auth.google.accounts import (
    AUTH_PROVIDER,
    GoogleAccountRefused,
    resolve_google_user,
)
from backend.core.auth.google.signin import (
    GoogleIdentity,
    GoogleSignInError,
    complete_google_signin,
    google_authorization_url,
    google_signin_enabled,
)
from backend.core.enterprise_hooks import resolve_request_host_tenant_async

router = APIRouter(prefix="/auth/google", tags=["auth"])
logger = logging.getLogger(__name__)

_SESSION_KEY = "_google_signin"
_CONTEXT_KEY = "_google_signin_context"
CALLBACK_PATH = "/api/auth/google/callback"


def callback_uri() -> str:
    """The redirect URI registered on the Google OAuth client, from configuration, not Host."""
    return f"{public_origin()}{CALLBACK_PATH}"


async def _require_lodge_host(request: Request) -> None:
    if not google_signin_enabled() or await resolve_request_host_tenant_async(request):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Sign in with Google is not available here.",
        )


@router.get("/authorize")
async def google_authorize(request: Request) -> RedirectResponse:
    await _require_lodge_host(request)
    reauth_user_id = await reauth_requester(request)
    await asyncio.to_thread(remember_signin_context, request, _CONTEXT_KEY, reauth_user_id)
    try:
        url = await google_authorization_url(
            request, redirect_uri=callback_uri(), session_key=_SESSION_KEY
        )
    except GoogleSignInError as exc:
        logger.warning("Sign in with Google could not start (%s): %s", exc.code, exc)
        return login_refusal_redirect("google", exc.code)
    return RedirectResponse(url=url, status_code=302)


def _sign_in(identity: GoogleIdentity, context: SignInContext, request: Request) -> SignedIn:
    return complete_external_signin(
        ExternalIdentity(
            provider=AUTH_PROVIDER,
            subject=identity.subject,
            email=identity.email,
            verified_email=identity.verified_email,
            display_name=identity.display_name,
        ),
        context,
        request,
        resolve=lambda session: resolve_google_user(session, identity),
        refused=GoogleAccountRefused,
    )


@router.get("/callback")
async def google_callback(request: Request) -> RedirectResponse:
    await _require_lodge_host(request)
    context = await asyncio.to_thread(pop_signin_context, request, _CONTEXT_KEY)
    try:
        identity = await complete_google_signin(
            request, redirect_uri=callback_uri(), session_key=_SESSION_KEY
        )
        signed_in = await asyncio.to_thread(_sign_in, identity, context, request)
    except GoogleSignInError as exc:
        logger.info("Sign in with Google refused (%s): %s", exc.code, exc)
        return login_refusal_redirect("google", exc.code, context.intent)
    return signed_in_redirect(signed_in, request)


__all__ = ["router"]
