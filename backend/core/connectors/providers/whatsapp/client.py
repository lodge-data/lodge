"""Requests to Meta's WhatsApp Cloud API and authentication of its webhooks.

A connection sends from one business phone number (its phone number ID) in
one WhatsApp Business Account, with a System User access token. Meta signs
every webhook delivery with the Meta app's secret (``X-Hub-Signature-256``)
and verifies a callback URL by echoing ``hub.challenge`` when the request
carries the verify token Lodge derives for that connection.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import uuid
from dataclasses import dataclass
from typing import Any, Callable

import httpx

# One E.164 rule for every messaging connector: the STOP list is keyed on it.
from backend.core.connectors.providers.twilio.client import normalize_phone

GRAPH_ORIGIN = "https://graph.facebook.com"
GRAPH_VERSION = "v27.0"
GRAPH_API = f"{GRAPH_ORIGIN}/{GRAPH_VERSION}"
TIMEOUT_SECONDS = 30.0

#: A free-form message outside the 24-hour customer service window.
OUTSIDE_WINDOW_ERROR = 131047
#: Meta could not deliver, for example to a number that is not on WhatsApp.
UNDELIVERABLE_ERROR = 131026

MAX_TEXT_CHARS = 4096
GRAPH_ID_RE = re.compile(r"[0-9]{1,32}\Z")
TEMPLATE_NAME_RE = re.compile(r"[a-z0-9_]{1,512}\Z")
LANGUAGE_RE = re.compile(r"[a-z]{2,3}(_[A-Z]{2})?\Z")


class WhatsAppError(RuntimeError):
    """A Graph request that failed, with whether Meta could have acted on it."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        code: int | None = None,
        response: Any = None,
        request_sent: bool = True,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.response = response
        self.request_sent = request_sent


@dataclass(frozen=True)
class WhatsAppAccount:
    """The validated identity and secrets of one connection."""

    phone_number_id: str
    business_account_id: str
    access_token: str
    app_secret: str

    @property
    def sender(self) -> str:
        """The opt-out ledger key: STOP is honored per sending number."""
        return f"whatsapp:{self.phone_number_id}"


def _single_line(value: Any, label: str) -> str:
    text = value.strip() if isinstance(value, str) else ""
    if not text or any(c in text for c in "\r\n"):
        raise ValueError(f"Enter the {label}.")
    return text


def graph_id(value: Any, label: str) -> str:
    text = str(value or "").strip()
    if not GRAPH_ID_RE.fullmatch(text):
        raise ValueError(f"The {label} is the number Meta shows for it, digits only.")
    return text


def account(credentials: dict[str, Any], config: dict[str, Any]) -> WhatsAppAccount:
    """The connection's account, or ``ValueError`` naming the field to fix."""
    return WhatsAppAccount(
        phone_number_id=graph_id(config.get("phone_number_id"), "phone number ID"),
        business_account_id=graph_id(
            config.get("business_account_id"), "WhatsApp Business Account ID"
        ),
        access_token=_single_line(credentials.get("access_token"), "access token"),
        app_secret=_single_line(credentials.get("app_secret"), "app secret"),
    )


def reported_phone(value: Any) -> str:
    """A number Meta reported (``from``, ``wa_id``), which it gives as digits only.

    Numbers a person enters go through ``normalize_phone``, which refuses digits
    without the plus rather than guess the country.
    """
    text = str(value or "")
    return normalize_phone("+" + text if text.isdigit() else text)


def verify_token(app_secret: str, connector_id: uuid.UUID) -> str:
    """The verify token Meta must echo for this connection's callback URL."""
    message = f"lodge-whatsapp-verify:{connector_id}".encode()
    return hmac.new(app_secret.encode(), message, hashlib.sha256).hexdigest()[:40]


def valid_signature(app_secret: str, body: bytes, header: str) -> bool:
    """``X-Hub-Signature-256`` is ``sha256=`` and the HMAC of the raw body."""
    if not header.startswith("sha256="):
        return False
    expected = hmac.new(app_secret.encode(), body, hashlib.sha256).hexdigest()
    return same_secret(expected, header.removeprefix("sha256="))


def same_secret(expected: str, presented: str) -> bool:
    """Constant-time equality that also refuses, rather than raises on, non-ASCII input."""
    return hmac.compare_digest(expected.encode(), presented.encode("utf-8", "replace"))


def _graph_error(status: int, payload: Any) -> WhatsAppError:
    found = payload.get("error") if isinstance(payload, dict) else None
    error: dict[str, Any] = found if isinstance(found, dict) else {}
    code = error.get("code") if isinstance(error.get("code"), int) else None
    found_details = error.get("error_data")
    details: dict[str, Any] = found_details if isinstance(found_details, dict) else {}
    meta_message = details.get("details") or error.get("message") or ""
    if code == OUTSIDE_WINDOW_ERROR:
        message = (
            "More than 24 hours have passed since this person last messaged you, so WhatsApp "
            "only allows an approved template message. Send a template message instead."
        )
    elif code == UNDELIVERABLE_ERROR:
        message = "WhatsApp could not deliver to this number. It may not be a WhatsApp account."
    elif status == 401 or code == 190:
        message = "Meta rejected the access token. Reconnect WhatsApp with a current token."
    else:
        message = f"Meta returned HTTP {status}" + (f": {meta_message}" if meta_message else ".")
    # A 4xx other than a timeout is Meta refusing the request outright.
    sent = not (400 <= status < 500 and status != 408)
    return WhatsAppError(
        message, status_code=status, code=code, response=payload, request_sent=sent
    )


def graph_request(
    method: str,
    path: str,
    token: str,
    *,
    body: dict[str, Any] | None = None,
    params: dict[str, str] | None = None,
    before_send: Callable[[], None] | None = None,
) -> dict[str, Any]:
    """One Graph request to a fixed path; the JSON object Meta returned."""
    if before_send is not None:
        before_send()
    try:
        with httpx.Client(timeout=TIMEOUT_SECONDS, follow_redirects=False) as client:
            response = client.request(
                method,
                f"{GRAPH_API}/{path.lstrip('/')}",
                params=params,
                json=body,
                headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
            )
    except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
        raise WhatsAppError(
            f"Lodge could not reach Meta ({type(exc).__name__}), so nothing was sent.",
            request_sent=False,
        ) from exc
    except httpx.RequestError as exc:
        raise WhatsAppError(
            f"Meta did not answer ({type(exc).__name__}). Check WhatsApp before sending again."
        ) from exc
    try:
        payload = response.json() if response.content else None
    except ValueError:
        payload = None
    if not 200 <= response.status_code < 300:
        raise _graph_error(response.status_code, payload)
    if not isinstance(payload, dict):
        raise WhatsAppError(
            "Meta accepted the request but returned an unexpected response.",
            status_code=response.status_code,
            response=response.text,
        )
    return payload
