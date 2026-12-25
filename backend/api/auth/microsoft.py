"""Sign in with Microsoft.

GET /auth/microsoft/authorize  -- start the sign-in at Microsoft
GET /auth/microsoft/callback   -- finish it, set the session cookies, return to the app

``authorize`` takes ``next`` (the in-app return path) and, from the signup
page, ``intent``, ``idea``, ``use_case``, ``plan``, ``interval``, ``ref``, ``utm_*`` and
``posthog_distinct_id``. A person with no Lodge account whose email Microsoft
vouches for gets a new Free organization when self-serve signup is enabled,
and lands on its first page. With ``intent=reauth`` a signed-in person confirms
it is them: no session is issued, and the result returns to account settings
(``backend.api.auth.external_signin``).

Offered on Lodge hosts only. On an organization's custom domain the session
cookie must come from that domain, and the organization's own identity
provider (if any) is the way in there.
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
from backend.core.auth.microsoft.accounts import (
    AUTH_PROVIDER,
    MicrosoftAccountRefused,
    resolve_signin_user,
)
from backend.core.auth.microsoft.entra_tokens import MicrosoftIdentity
from backend.core.auth.microsoft.signin import (
    MicrosoftSignInError,
    complete_microsoft_signin,
    microsoft_authorization_url,
    microsoft_signin_enabled,
)
from backend.core.enterprise_hooks import resolve_request_host_tenant_async

router = APIRouter(prefix="/auth/microsoft", tags=["auth"])
logger = logging.getLogger(__name__)

_SESSION_KEY = "_microsoft_signin"
_CONTEXT_KEY = "_microsoft_signin_context"
CALLBACK_PATH = "/api/auth/microsoft/callback"


def callback_uri() -> str:
    """The redirect URI registered on the Entra app, from configuration, not Host."""
    return f"{public_origin()}{CALLBACK_PATH}"


async def _require_lodge_host(request: Request) -> None:
    if not microsoft_signin_enabled() or await resolve_request_host_tenant_async(request):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Sign in with Microsoft is not available here.",
        )


@router.get("/authorize")
async def microsoft_authorize(request: Request) -> RedirectResponse:
    await _require_lodge_host(request)
    reauth_user_id = await reauth_requester(request)
    await asyncio.to_thread(remember_signin_context, request, _CONTEXT_KEY, reauth_user_id)
    url = microsoft_authorization_url(
        request, redirect_uri=callback_uri(), session_key=_SESSION_KEY
    )
    return RedirectResponse(url=url, status_code=302)


def _sign_in(identity: MicrosoftIdentity, context: SignInContext, request: Request) -> SignedIn:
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
        resolve=lambda session: resolve_signin_user(session, identity),
        refused=MicrosoftAccountRefused,
    )


@router.get("/callback")
async def microsoft_callback(request: Request) -> RedirectResponse:
    await _require_lodge_host(request)
    context = await asyncio.to_thread(pop_signin_context, request, _CONTEXT_KEY)
    try:
        identity = await complete_microsoft_signin(
            request, redirect_uri=callback_uri(), session_key=_SESSION_KEY
        )
        signed_in = await asyncio.to_thread(_sign_in, identity, context, request)
    except MicrosoftSignInError as exc:
        logger.info("Sign in with Microsoft refused (%s): %s", exc.code, exc)
        return login_refusal_redirect("microsoft", exc.code, context.intent)
    return signed_in_redirect(signed_in, request)


__all__ = ["router"]
