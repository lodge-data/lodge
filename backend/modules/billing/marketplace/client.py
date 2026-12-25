"""The Microsoft Marketplace SaaS Fulfillment API (version 2018-08-31).

Lodge calls it as its fulfillment app registration
(``settings.microsoft_marketplace_*``) with a client-credentials token for the
Marketplace API resource. Calls are synchronous: the landing page and the
webhook run them in a worker thread, and the daily reconciliation runs them
inline.
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

import httpx

from backend.config import settings

logger = logging.getLogger(__name__)

#: The Marketplace SaaS API's application ID: the resource Lodge's token is
#: for, and the ``appid``/``azp`` of the token on Microsoft's webhook calls.
MARKETPLACE_API_APP_ID = "20e940b3-4c77-4b0b-9a53-9e16a1b010a7"
API_BASE = "https://marketplaceapi.microsoft.com/api/saas/subscriptions"
API_VERSION = "2018-08-31"
_TOKEN_URL = "https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token"
_TIMEOUT = httpx.Timeout(15.0)
#: One pooled client for every call, so the daily reconciliation and the
#: landing page reuse connections to Microsoft. httpx clients are thread-safe.
_http = httpx.Client(timeout=_TIMEOUT)
#: Renew the publisher token this long before Microsoft says it expires.
_TOKEN_MARGIN_SECONDS = 300


class MarketplaceApiError(RuntimeError):
    """A Fulfillment API call failed. ``status`` is Microsoft's HTTP status, or None."""

    def __init__(self, message: str, *, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


def marketplace_enabled() -> bool:
    """Whether the fulfillment app is configured, and so the landing page and webhook are on."""
    return bool(
        settings.microsoft_marketplace_tenant_id
        and settings.microsoft_marketplace_client_id
        and settings.microsoft_marketplace_client_secret
    )


@dataclass(frozen=True)
class Party:
    """The purchaser or the beneficiary of a subscription, as Microsoft identifies them."""

    tenant_id: str | None
    object_id: str | None
    email: str | None

    @classmethod
    def read(cls, data: Any) -> Party:
        data = data if isinstance(data, dict) else {}
        email = _text(data.get("emailId"))
        return cls(
            tenant_id=_text(data.get("tenantId")),
            object_id=_text(data.get("objectId")),
            email=email.lower() if email else None,
        )

    @property
    def subject(self) -> str | None:
        """``<tid>:<oid>``, the key Sign in with Microsoft identifies a person by."""
        if self.tenant_id and self.object_id:
            return f"{self.tenant_id}:{self.object_id}"
        return None


@dataclass(frozen=True)
class Subscription:
    """The parts of a Microsoft SaaS subscription Lodge mirrors."""

    id: str
    name: str | None
    offer_id: str
    plan_id: str
    status: str
    is_test: bool
    purchaser: Party
    beneficiary: Party

    @classmethod
    def read(cls, data: dict[str, Any]) -> Subscription:
        """Read a Get subscription body, or the ``subscription`` object of a resolve."""
        subscription_id = _text(data.get("id"))
        offer_id = _text(data.get("offerId"))
        plan_id = _text(data.get("planId"))
        status = _text(data.get("saasSubscriptionStatus"))
        if not (subscription_id and offer_id and plan_id and status):
            raise MarketplaceApiError("Microsoft returned an incomplete subscription")
        return cls(
            id=subscription_id,
            name=_text(data.get("name")),
            offer_id=offer_id,
            plan_id=plan_id,
            status=status,
            is_test=data.get("isTest") is True,
            purchaser=Party.read(data.get("purchaser")),
            beneficiary=Party.read(data.get("beneficiary")),
        )


@dataclass(frozen=True)
class Operation:
    """One webhook operation as the Operations API reports it."""

    id: str
    subscription_id: str
    action: str
    plan_id: str | None

    @classmethod
    def read(cls, data: dict[str, Any]) -> Operation:
        operation_id = _text(data.get("id"))
        subscription_id = _text(data.get("subscriptionId"))
        action = _text(data.get("action"))
        if not (operation_id and subscription_id and action):
            raise MarketplaceApiError("Microsoft returned an incomplete operation")
        return cls(
            id=operation_id,
            subscription_id=subscription_id,
            action=action,
            plan_id=_text(data.get("planId")),
        )


def _text(value: Any) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


class _PublisherToken:
    """The fulfillment app's access token, shared by every caller until it nears expiry."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._token: str | None = None
        self._expires_at = 0.0

    def get(self) -> str:
        with self._lock:
            if self._token is None or time.time() >= self._expires_at:
                self._token, lifetime = _request_publisher_token()
                self._expires_at = time.time() + max(lifetime - _TOKEN_MARGIN_SECONDS, 0)
            return self._token

    def clear(self) -> None:
        with self._lock:
            self._token = None


_publisher_token = _PublisherToken()


def _request_publisher_token() -> tuple[str, int]:
    form = {
        "grant_type": "client_credentials",
        "client_id": settings.microsoft_marketplace_client_id,
        "client_secret": settings.microsoft_marketplace_client_secret,
        "scope": f"{MARKETPLACE_API_APP_ID}/.default",
    }
    url = _TOKEN_URL.format(tenant=quote(settings.microsoft_marketplace_tenant_id, safe=""))
    try:
        response = _http.post(url, data=form)
    except httpx.HTTPError as exc:
        raise MarketplaceApiError("Microsoft token endpoint unreachable") from exc
    body = _json(response)
    token = body.get("access_token") if isinstance(body, dict) else None
    if response.status_code != 200 or not isinstance(token, str):
        raise MarketplaceApiError(
            "Microsoft refused the fulfillment app's credentials", status=response.status_code
        )
    lifetime = body.get("expires_in")
    try:
        seconds = int(lifetime)
    except (TypeError, ValueError):
        seconds = 3600
    return token, seconds


def _json(response: httpx.Response) -> Any:
    try:
        return response.json()
    except ValueError:
        return None


def _call(
    method: str,
    path: str,
    *,
    headers: dict[str, str] | None = None,
    body: dict[str, Any] | None = None,
) -> httpx.Response:
    """One Fulfillment API call; a 401 renews the token once, any other error status raises."""
    url = f"{API_BASE}{path}"
    for attempt in (1, 2):
        request_headers = {
            "authorization": f"Bearer {_publisher_token.get()}",
            "content-type": "application/json",
            **(headers or {}),
        }
        try:
            response = _http.request(
                method,
                url,
                params={"api-version": API_VERSION},
                headers=request_headers,
                json=body,
            )
        except httpx.HTTPError as exc:
            raise MarketplaceApiError(f"Microsoft {method} {path} unreachable") from exc
        if response.status_code == 401 and attempt == 1:
            _publisher_token.clear()
            continue
        if response.status_code >= 400:
            raise MarketplaceApiError(
                f"Microsoft {method} {path} answered {response.status_code}",
                status=response.status_code,
            )
        return response
    raise AssertionError("unreachable")


def _object(response: httpx.Response, what: str) -> dict[str, Any]:
    body = _json(response)
    if not isinstance(body, dict):
        raise MarketplaceApiError(f"Microsoft returned no {what}")
    return body


def resolve(marketplace_token: str) -> Subscription:
    """The subscription a landing-page ``token`` names. Microsoft answers 400 for a bad token."""
    response = _call("POST", "/resolve", headers={"x-ms-marketplace-token": marketplace_token})
    body = _object(response, "resolved subscription")
    subscription = body.get("subscription")
    if not isinstance(subscription, dict):
        raise MarketplaceApiError("Microsoft resolved no subscription")
    return Subscription.read(subscription)


def get_subscription(subscription_id: str) -> Subscription:
    response = _call("GET", f"/{quote(subscription_id, safe='')}")
    return Subscription.read(_object(response, "subscription"))


def activate(subscription_id: str) -> None:
    """Start billing. Microsoft charges the buyer only once this succeeds."""
    _call("POST", f"/{quote(subscription_id, safe='')}/activate", body={})


def get_operation(subscription_id: str, operation_id: str) -> Operation:
    path = f"/{quote(subscription_id, safe='')}/operations/{quote(operation_id, safe='')}"
    return Operation.read(_object(_call("GET", path), "operation"))


def report_operation(subscription_id: str, operation_id: str, *, succeeded: bool) -> None:
    """Tell Microsoft whether Lodge applied a plan change or reinstatement.

    409 means Microsoft already settled the operation (a newer one won, or
    an earlier report of this one arrived), so there is nothing left to say.
    """
    path = f"/{quote(subscription_id, safe='')}/operations/{quote(operation_id, safe='')}"
    try:
        _call("PATCH", path, body={"status": "Success" if succeeded else "Failure"})
    except MarketplaceApiError as exc:
        if exc.status != 409:
            raise
        logger.info("Microsoft operation %s was already settled", operation_id)


__all__ = [
    "MARKETPLACE_API_APP_ID",
    "MarketplaceApiError",
    "Operation",
    "Party",
    "Subscription",
    "activate",
    "get_operation",
    "get_subscription",
    "marketplace_enabled",
    "report_operation",
    "resolve",
]
