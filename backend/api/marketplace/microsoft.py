"""Microsoft Marketplace fulfillment: the landing page's sign-in and Microsoft's webhook.

GET  /marketplace/microsoft/start     -- resolve the purchase token, then sign in with Microsoft
GET  /marketplace/microsoft/callback  -- configure the organization, activate, sign the buyer in
POST /marketplace/microsoft/webhook   -- apply one subscription change Microsoft reports

The landing page (``/marketplace/microsoft`` in the web app) sends the buyer
to ``start`` with the ``token`` Microsoft put on its URL. Only the
subscription id is kept in the browser session across the Microsoft
sign-in; the callback re-reads the subscription from Microsoft. A refusal
returns to the landing page as a stable ``error`` code, never as text.
Offered on Lodge hosts only, like Sign in with Microsoft.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode

from fastapi import APIRouter, HTTPException, Request, status
from fastapi.responses import RedirectResponse
from pydantic import BaseModel

from backend.api.auth.dependencies import _set_auth_cookies
from backend.api.connectors.webhooks import read_bounded_body
from backend.api.deps import get_session
from backend.api.oauth.config import public_origin
from backend.config import settings
from backend.core.auth import tokens
from backend.core.auth.base import AuthToken, AuthUser
from backend.core.auth.microsoft.accounts import resolve_signin_user
from backend.core.auth.microsoft.entra_tokens import (
    EntraTokenError,
    MicrosoftIdentity,
    validate_service_token,
)
from backend.core.auth.microsoft.signin import (
    MicrosoftSignInError,
    complete_microsoft_signin,
    microsoft_authorization_url,
    microsoft_signin_enabled,
)
from backend.core.enterprise_hooks import resolve_request_host_tenant_async
from backend.core.ops.audit_log import record_auth_failure, record_event
from backend.modules.billing.marketplace import client
from backend.modules.billing.marketplace.operations import apply_operation
from backend.modules.billing.marketplace.subscriptions import (
    MarketplaceRefused,
    configure_organization,
    lodge_status,
    mark_activated,
    subscription_row,
)
from backend.modules.tenants.self_serve import first_login_path

router = APIRouter(prefix="/marketplace/microsoft", tags=["billing"])
logger = logging.getLogger(__name__)

LANDING_PATH = "/marketplace/microsoft"
CALLBACK_PATH = "/api/marketplace/microsoft/callback"
_SIGNIN_KEY = "_microsoft_marketplace_signin"
_PURCHASE_KEY = "_microsoft_marketplace_purchase"
#: Long enough to sign in with Microsoft, short enough that a stale tab does not configure.
_PURCHASE_LIFETIME_SECONDS = 15 * 60


class WebhookReceipt(BaseModel):
    outcome: str


@dataclass(frozen=True)
class _SignedIn:
    token: AuthToken
    needs_activation: bool
    #: Where the buyer lands: a new organization's first project, else the app.
    landing_path: str


def callback_uri() -> str:
    """The redirect URI registered on the Sign in with Microsoft app, from configuration."""
    return f"{public_origin()}{CALLBACK_PATH}"


def _landing_redirect(code: str) -> RedirectResponse:
    query = urlencode({"error": code})
    return RedirectResponse(url=f"{public_origin()}{LANDING_PATH}?{query}", status_code=302)


async def _require_lodge_host(request: Request) -> None:
    available = client.marketplace_enabled() and microsoft_signin_enabled()
    if not available or await resolve_request_host_tenant_async(request):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Microsoft Marketplace sign-up is not available here.",
        )


@router.get("/start")
async def marketplace_start(request: Request) -> RedirectResponse:
    """Check the purchase token with Microsoft, then send the buyer to sign in."""
    await _require_lodge_host(request)
    token = (request.query_params.get("token") or "").strip()
    if not token:
        return _landing_redirect("missing_token")
    try:
        subscription = await asyncio.to_thread(client.resolve, token)
    except client.MarketplaceApiError as exc:
        logger.info("Microsoft Marketplace token not resolved (%s): %s", exc.status, exc)
        return _landing_redirect("invalid_token" if exc.status == 400 else "unavailable")
    try:
        if lodge_status(subscription.status) == "unsubscribed":
            return _landing_redirect("unsubscribed")
    except MarketplaceRefused as exc:
        return _landing_redirect(exc.code)
    request.session[_PURCHASE_KEY] = {"id": subscription.id, "started_at": int(time.time())}
    try:
        url = microsoft_authorization_url(
            request, redirect_uri=callback_uri(), session_key=_SIGNIN_KEY
        )
    except MicrosoftSignInError as exc:
        return _landing_redirect(exc.code)
    return RedirectResponse(url=url, status_code=302)


def _pending_purchase(request: Request) -> str:
    pending = request.session.pop(_PURCHASE_KEY, None)
    started = pending.get("started_at") if isinstance(pending, dict) else None
    subscription_id = pending.get("id") if isinstance(pending, dict) else None
    fresh = isinstance(started, int) and time.time() - started <= _PURCHASE_LIFETIME_SECONDS
    if not fresh or not isinstance(subscription_id, str):
        raise MarketplaceRefused("expired", "The purchase sign-in expired or is missing.")
    return subscription_id


def _actor(user: Any) -> AuthUser:
    return AuthUser(
        user_id=str(user.id),
        email=user.email,
        display_name=user.display_name,
        is_admin=user.is_admin,
        tenant_id=user.tenant_id,
    )


def _configure(
    subscription: client.Subscription, identity: MicrosoftIdentity, request: Request
) -> _SignedIn:
    """Configure (or re-enter) the organization and issue the session tokens."""
    ip = request.client.host if request.client else None
    agent = request.headers.get("user-agent")
    with get_session() as session:
        try:
            configured = configure_organization(session, subscription, identity)
            user = configured.user
            if not configured.created:
                # A returning administrator is held to every Sign in with
                # Microsoft refusal: deactivation, the organization's own
                # single sign-on, two-step verification.
                user, _linked = resolve_signin_user(session, identity)
        except (MarketplaceRefused, MicrosoftSignInError) as exc:
            session.rollback()
            record_auth_failure(
                session=session,
                event_type="auth.microsoft_marketplace.rejected",
                actor_email=identity.email or identity.subject,
                reason=exc.code,
                ip_address=ip,
                user_agent=agent,
                extra_details={
                    "microsoft_subject": identity.subject,
                    "subscription": subscription.id,
                },
            )
            raise
        session.commit()
        record_event(
            session=session,
            event_type="login.success",
            actor=_actor(user),
            ip_address=ip,
            user_agent=agent,
            details={"method": "microsoft_marketplace"},
        )
        first_project = configured.first_project_id
        return _SignedIn(
            token=tokens.issue_token_pair(user),
            needs_activation=configured.row.activated_at is None,
            landing_path="/"
            if first_project is None
            else first_login_path(first_project, starting_use_case=None),
        )


def _record_activation(subscription_id: str) -> None:
    with get_session() as session:
        row = subscription_row(session, subscription_id)
        if row is not None and row.activated_at is None:
            mark_activated(session, row)
            session.commit()


async def _activate(subscription_id: str) -> None:
    """Tell Microsoft to start billing. A failure is retried by the daily reconciliation."""
    try:
        await asyncio.to_thread(client.activate, subscription_id)
    except client.MarketplaceApiError as exc:
        logger.warning(
            "Activating Microsoft subscription %s failed (%s); reconciliation retries it",
            subscription_id,
            exc.status,
        )
        return
    await asyncio.to_thread(_record_activation, subscription_id)


@router.get("/callback")
async def marketplace_callback(request: Request) -> RedirectResponse:
    await _require_lodge_host(request)
    try:
        subscription_id = _pending_purchase(request)
        identity = await complete_microsoft_signin(
            request, redirect_uri=callback_uri(), session_key=_SIGNIN_KEY
        )
        subscription = await asyncio.to_thread(client.get_subscription, subscription_id)
        signed_in = await asyncio.to_thread(_configure, subscription, identity, request)
    except (MarketplaceRefused, MicrosoftSignInError) as exc:
        logger.info("Microsoft Marketplace sign-up refused (%s): %s", exc.code, exc)
        return _landing_redirect(exc.code)
    except client.MarketplaceApiError as exc:
        logger.warning("Microsoft Marketplace subscription unreadable (%s): %s", exc.status, exc)
        return _landing_redirect("unavailable")
    if signed_in.needs_activation:
        await _activate(subscription.id)
    redirect = RedirectResponse(url=f"{public_origin()}{signed_in.landing_path}", status_code=302)
    _set_auth_cookies(redirect, signed_in.token, request)
    return redirect


def _bearer(request: Request) -> str:
    scheme, _, credentials = (request.headers.get("authorization") or "").partition(" ")
    if scheme.lower() != "bearer" or not credentials.strip():
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Bearer token required")
    return credentials.strip()


def _notification(payload: bytes) -> tuple[str, str, str | None]:
    """The operation id, subscription id and action Microsoft's request body names."""
    try:
        body = json.loads(payload)
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Body is not JSON") from exc
    if not isinstance(body, dict):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Body is not an object")
    operation_id = body.get("id")
    subscription_id = body.get("subscriptionId")
    action = body.get("action")
    if not isinstance(operation_id, str) or not isinstance(subscription_id, str):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Body names no operation")
    return operation_id, subscription_id, action if isinstance(action, str) else None


def _apply(operation: client.Operation) -> Any:
    with get_session() as session:
        applied = apply_operation(session, operation)
        session.commit()
    return applied


@router.post("/webhook", response_model=WebhookReceipt)
async def receive_microsoft_webhook(request: Request) -> WebhookReceipt:
    """Apply one operation once. A failure answers 5xx so Microsoft redelivers it.

    The caller must hold an Entra token Microsoft's Marketplace issued to
    Lodge's fulfillment app. The operation is then read back from Microsoft,
    and only Microsoft's own record of it is applied.
    """
    if not client.marketplace_enabled():
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Microsoft Marketplace is off")
    try:
        token = _bearer(request)
        # In a thread: the first call fetches Entra's signing keys.
        await asyncio.to_thread(
            lambda: validate_service_token(
                token,
                audience=settings.microsoft_marketplace_client_id,
                tenant_id=settings.microsoft_marketplace_tenant_id,
                caller_app_id=client.MARKETPLACE_API_APP_ID,
            )
        )
    except EntraTokenError as exc:
        logger.warning("Microsoft Marketplace webhook token refused: %s", exc)
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid token") from exc
    operation_id, subscription_id, action = _notification(await read_bounded_body(request))
    try:
        operation = await asyncio.to_thread(client.get_operation, subscription_id, operation_id)
    except client.MarketplaceApiError as exc:
        if exc.status == 404:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Unknown operation") from exc
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, "Microsoft unreachable") from exc
    if operation.subscription_id != subscription_id or (action and action != operation.action):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Operation does not match the body")
    applied = await asyncio.to_thread(_apply, operation)
    if applied.answer is not None:
        try:
            await asyncio.to_thread(
                client.report_operation,
                operation.subscription_id,
                operation.id,
                succeeded=applied.answer,
            )
        except client.MarketplaceApiError as exc:
            raise HTTPException(status.HTTP_502_BAD_GATEWAY, "Microsoft unreachable") from exc
    return WebhookReceipt(outcome=applied.outcome)


__all__ = ["router"]
