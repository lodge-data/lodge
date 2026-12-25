"""Google sign-in for the guests of a ``guest_link`` app.

* ``GET /public-apps/{link}/guest/google`` sends the guest to Google. ``state``,
  the ``nonce``, the PKCE verifier and the app link wait in a signed, short-lived
  cookie scoped to this host's callback.
* ``GET /public-apps/guest/google/callback`` is the one redirect URI Google
  knows. It checks ``state``, exchanges the code, and, when Google verified the
  address of an invited guest, sends the browser back to the app with a
  single-use sign-in link in the address fragment, exactly where an emailed
  link puts it. The page exchanges that link for a session the usual way.

* ``GET /public-apps/guest-apps/{org}/google`` starts the same sign-in from an
  organization's Apps page. The callback signs the guest in to the app their
  Apps page signs in through (their oldest granted app) and returns to the
  Apps page with that link and the app's own link in the fragment.

The callback lives on the host the sign-in began on: the deployment origin, or
a verified custom domain of the app's own tenant. Register
``<origin>/api/public-apps/guest/google/callback`` as an authorized redirect URI
of the Google client. Every failure returns to the app with
``#lodge_guest_google=failed``; an address Google verified that is not an
invited, unsuspended guest of the app's tenant returns ``=not_invited``.
"""

from __future__ import annotations

import asyncio
import hmac
import logging
import secrets
import uuid
from urllib.parse import quote, urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from itsdangerous import BadData, URLSafeTimedSerializer

from backend.api.public_apps.guest_apps_sign_in import guest_sign_in, organization_for
from backend.api.public_apps.scope import (
    NO_STORE_HEADERS,
    PublicAppRequest,
    public_app_entry,
    public_not_found,
)
from backend.config import settings
from backend.core.connectors.oauth.flow import generate_pkce_pair, generate_state
from backend.core.connectors.oauth.providers import OAuthConfigError
from backend.core.db.session import get_session
from backend.core.enterprise_hooks import (
    configured_frontend_origin,
    resolve_request_host_tenant_async,
)
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ops.audit_log import record_event
from backend.modules.guests.emails import APP_FRAGMENT_PARAM, LINK_FRAGMENT_PARAM
from backend.modules.guests.google import (
    GoogleSignInFailed,
    authorize_url,
    issue_google_link,
    verified_google_email,
)
from backend.modules.public_apps.access import ACCESS_GUEST_LINK

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/public-apps", tags=["public-apps"])

# The edge forwards this cookie alone, only on the Google callback.
PENDING_COOKIE = "lodge_guest_google"
PENDING_TTL_SECONDS = 600
PENDING_SALT = "public-app-guest-google"
#: The fragment key the page reads an unsuccessful outcome from.
OUTCOME_PARAM = "lodge_guest_google"
CALLBACK_ROUTE = "public_app_guest_google_callback"


def _app_url(origin: str, link: str, fragment: str) -> str:
    return f"{origin}/a/{quote(link, safe='')}#{fragment}"


def _apps_page_url(origin: str, org: str, fragment: str) -> str:
    return f"{origin}/apps?org={quote(org, safe='')}#{fragment}"


def _return_url(pending: dict[str, str], fragment: str) -> str:
    """Where the sign-in began: an app's page, or an organization's Apps page."""
    if pending.get("apps"):
        return _apps_page_url(pending["origin"], pending["apps"], fragment)
    return _app_url(pending["origin"], pending["link"], fragment)


def _redirect(url: str) -> RedirectResponse:
    return RedirectResponse(url, status_code=302, headers=NO_STORE_HEADERS)


async def _sign_in_origin(request: Request, tenant_id: uuid.UUID | None) -> str | None:
    """The browser-facing origin this sign-in starts and ends on, or ``None``.

    A verified custom domain counts only for the app's own tenant.
    """
    host_tenant = await resolve_request_host_tenant_async(request)
    if host_tenant is not None:
        return host_tenant.origin if host_tenant.tenant_id == tenant_id else None
    return configured_frontend_origin()


def _callback_uri(request: Request, origin: str) -> str:
    return f"{origin}{urlsplit(str(request.url_for(CALLBACK_ROUTE))).path}"


@router.get(
    "/{token}/guest/google",
    status_code=302,
    operation_id="public_app_guest_google_start",
)
async def start_google_sign_in(
    request: Request, app: PublicAppRequest = Depends(public_app_entry)
) -> RedirectResponse:
    """Send the guest to Google to sign in. A non-guest app is a 404."""

    scope = app.scope
    if scope.mode != ACCESS_GUEST_LINK or scope.app_workspace_id is None:
        raise public_not_found()
    origin = await _sign_in_origin(request, scope.tenant_id)
    if origin is None:
        raise public_not_found()
    return await _start(request, scope.tenant_id, origin, link=app.token, apps="")


@router.get(
    "/guest-apps/{org}/google",
    status_code=302,
    operation_id="public_guest_apps_google_start",
)
async def start_apps_page_google_sign_in(request: Request, org: str) -> RedirectResponse:
    """Send a guest on their organization's Apps page to Google to sign in."""

    organization = await organization_for(request, org)
    origin = await _sign_in_origin(request, organization.tenant_id)
    if origin is None:
        raise public_not_found()
    return await _start(request, organization.tenant_id, origin, link="", apps=organization.slug)


async def _start(
    request: Request, tenant_id: uuid.UUID | None, origin: str, *, link: str, apps: str
) -> RedirectResponse:
    pending_values = {"link": link, "apps": apps, "origin": origin}
    state, nonce = generate_state(), secrets.token_urlsafe(32)
    verifier, challenge = generate_pkce_pair()
    redirect_uri = _callback_uri(request, origin)
    try:
        target = await asyncio.to_thread(
            authorize_url,
            tenant_id,
            redirect_uri=redirect_uri,
            state=state,
            nonce=nonce,
            code_challenge=challenge,
        )
    except OAuthConfigError:
        logger.warning("guest Google sign-in has no Google client for tenant %s", tenant_id)
        return _redirect(_return_url(pending_values, f"{OUTCOME_PARAM}=failed"))
    pending = _pending_serializer().dumps(
        {"state": state, "nonce": nonce, "verifier": verifier, **pending_values}
    )
    response = _redirect(target)
    response.set_cookie(
        PENDING_COOKIE,
        pending,
        max_age=PENDING_TTL_SECONDS,
        path=urlsplit(redirect_uri).path,
        secure=origin.startswith("https://"),
        httponly=True,
        samesite="lax",
    )
    return response


def _pending_serializer() -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(settings.secret_key, salt=PENDING_SALT)


def _pending(request: Request) -> dict[str, str] | None:
    cookie = request.cookies.get(PENDING_COOKIE)
    if not cookie:
        return None
    try:
        raw = _pending_serializer().loads(cookie, max_age=PENDING_TTL_SECONDS)
    except BadData:
        return None
    keys = ("state", "nonce", "verifier", "link", "origin")
    if not isinstance(raw, dict) or not all(isinstance(raw.get(key), str) for key in keys):
        return None
    apps = raw.get("apps", "")
    if not isinstance(apps, str) or (not apps and not raw["link"]):
        return None
    return {**{key: raw[key] for key in keys}, "apps": apps}


def _return_to_app(request: Request, pending: dict[str, str], fragment: str) -> RedirectResponse:
    origin = pending["origin"]
    response = _redirect(_return_url(pending, fragment))
    response.delete_cookie(
        PENDING_COOKIE,
        path=urlsplit(_callback_uri(request, origin)).path,
        secure=origin.startswith("https://"),
        httponly=True,
        samesite="lax",
    )
    return response


def _issue_link(tenant_id: uuid.UUID | None, app_workspace_id: uuid.UUID, email: str) -> str | None:
    with get_session() as session, tenant_scope(tenant_id):
        issued = issue_google_link(
            session, tenant_id=tenant_id, app_workspace_id=app_workspace_id, email=email
        )
        if issued is None:
            return None
        secret, guest = issued
        record_event(
            session=session,
            event_type="guest.sign_in_link_issued",
            target_type="guest",
            target_id=str(guest.id),
            details={"app_workspace_id": str(app_workspace_id), "requested_by": "google"},
        )
        session.commit()
    return secret


@router.get(
    "/guest/google/callback",
    name=CALLBACK_ROUTE,
    status_code=302,
    operation_id="public_app_guest_google_callback",
)
async def finish_google_sign_in(request: Request) -> RedirectResponse:
    """Google's answer: back to the app with a sign-in link, or with why not."""

    pending = _pending(request)
    if pending is None:
        raise HTTPException(
            status_code=400,
            detail="This sign-in expired or began in another browser. Start again from the app.",
            headers=NO_STORE_HEADERS,
        )
    origin, link = pending["origin"], pending["link"]
    failed = _return_to_app(request, pending, f"{OUTCOME_PARAM}=failed")
    returned_state = request.query_params.get("state") or ""
    code = request.query_params.get("code")
    if not hmac.compare_digest(returned_state, pending["state"]) or not code:
        # A refusal at Google, a cancelled consent, or a forged return.
        return failed
    if pending["apps"]:
        return await _finish_apps_page(request, pending, code, failed)
    app = await public_app_entry(request, token=link)
    scope = app.scope
    if (
        scope.mode != ACCESS_GUEST_LINK
        or scope.app_workspace_id is None
        or await _sign_in_origin(request, scope.tenant_id) != origin
    ):
        return failed
    try:
        email = await asyncio.to_thread(
            verified_google_email,
            scope.tenant_id,
            code=code,
            code_verifier=pending["verifier"],
            redirect_uri=_callback_uri(request, origin),
            nonce=pending["nonce"],
        )
    except GoogleSignInFailed as exc:
        logger.info("guest Google sign-in refused: %s", exc)
        return failed
    secret = await asyncio.to_thread(_issue_link, scope.tenant_id, scope.app_workspace_id, email)
    if secret is None:
        return _return_to_app(request, pending, f"{OUTCOME_PARAM}=not_invited")
    return _return_to_app(request, pending, f"{LINK_FRAGMENT_PARAM}={secret}")


def _apps_page_link(tenant_id: uuid.UUID, email: str) -> tuple[str, str] | None:
    """A sign-in link for the guest at ``email`` and the app it signs in to."""

    found = guest_sign_in(tenant_id, email)
    if found is None:
        return None
    _guest_id, app = found
    secret = _issue_link(tenant_id, app.app_workspace_id, email)
    return (secret, app.link) if secret is not None else None


async def _finish_apps_page(
    request: Request, pending: dict[str, str], code: str, failed: RedirectResponse
) -> RedirectResponse:
    """Google's answer for a sign-in begun on an organization's Apps page."""

    try:
        organization = await organization_for(request, pending["apps"])
    except HTTPException:
        return failed
    if await _sign_in_origin(request, organization.tenant_id) != pending["origin"]:
        return failed
    try:
        email = await asyncio.to_thread(
            verified_google_email,
            organization.tenant_id,
            code=code,
            code_verifier=pending["verifier"],
            redirect_uri=_callback_uri(request, pending["origin"]),
            nonce=pending["nonce"],
        )
    except GoogleSignInFailed as exc:
        logger.info("guest Google sign-in refused: %s", exc)
        return failed
    issued = await asyncio.to_thread(_apps_page_link, organization.tenant_id, email)
    if issued is None:
        return _return_to_app(request, pending, f"{OUTCOME_PARAM}=not_invited")
    secret, link = issued
    return _return_to_app(
        request, pending, f"{LINK_FRAGMENT_PARAM}={secret}&{APP_FRAGMENT_PARAM}={link}"
    )


__all__ = ["router"]
