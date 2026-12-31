"""Outbound transactional email via the Resend HTTP API.

One integration, multiple consumers: the ontology operation ``email``
execution adapter and the managed-pipeline notification node ``email``
destination both send through :func:`send_tenant_email`.

The Resend API key is a tenant-scoped credential in the encrypted
``tenant_secrets`` store under :data:`RESEND_API_KEY_SECRET`. The key never
appears in operation-type ``adapter_config`` or pipeline node config
(not even as ciphertext), so those config payloads stay safe to return
from read endpoints and to round-trip through updates. Rotation is one
``set_secret`` write through the tenant-secrets admin API.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from typing import Any

import httpx
from sqlmodel import Session

RESEND_API_URL = "https://api.resend.com/emails"
# nosec B105 — secrets-store key name, not a credential.
RESEND_API_KEY_SECRET = "resend.api_key"
# The Resend sender identity (verified from address + optional reply-to) lives
# in the same encrypted tenant-secrets store as the API key so all email
# delivery config is set in one place (the admin Integrations page). These are
# store key names, not credentials.
RESEND_FROM_ADDRESS_SECRET = "resend.from_address"  # nosec B105
RESEND_REPLY_TO_SECRET = "resend.reply_to"  # nosec B105

_SEND_TIMEOUT_SECONDS = 10.0

# Every outbound email provider Lodge can deliver through. The single
# source of truth for the adapter/writeback/validation provider switches
# and the notification-node schema enum.
EMAIL_PROVIDERS = ("resend", "gmail", "smtp")


# Minimal sound address shape: one @, non-empty local part, dotted domain,
# and no whitespace/control characters anywhere (JSON transport means no real
# header-injection surface, but reject the malformed early and loudly).
# The dot is the first one that can end the domain's first label, so a long run
# of dots has one reading and matching stays linear.
_RECIPIENT_SHAPE = re.compile(r"[^@\s]+@[^@\s][^@\s.]*\.[^@\s]+")


def is_email_shaped(value: str) -> bool:
    """Whether ``value`` is a minimally well-formed email address (the send
    path's own contract). Shared so any write path that stores an address
    validates it exactly as the send path validates recipients -- one regex,
    no drift."""
    return bool(_RECIPIENT_SHAPE.fullmatch(value))


class EmailDeliveryError(Exception):
    """The email could not be validated or delivered."""


def normalize_recipients(value: Any) -> list[str]:
    """Coerce a recipient value (one address or a list) into a validated list.

    Raises :class:`EmailDeliveryError` on empty input or on any entry that
    is not an address-shaped string.
    """
    if isinstance(value, str):
        candidates: list[Any] = [value]
    elif isinstance(value, (list, tuple)):
        candidates = list(value)
    else:
        raise EmailDeliveryError("email 'to' must be an address or a list of addresses")
    recipients = [str(item).strip() for item in candidates if str(item).strip()]
    if not recipients:
        raise EmailDeliveryError("email requires at least one 'to' recipient")
    for recipient in recipients:
        if not _RECIPIENT_SHAPE.fullmatch(recipient):
            raise EmailDeliveryError(f"email recipient {recipient!r} is not an address")
    return recipients


def validate_message_fields(
    *,
    subject: str,
    text: str | None,
    html: str | None,
    reply_to: str | None,
) -> tuple[str, str, str, str]:
    """One message contract for every provider: a non-empty CR/LF-free
    subject, at least one body, and an address-shaped reply_to when
    given. Returns ``(subject, text, html, reply_to)`` normalized."""
    subject_text = (subject or "").replace("\r", " ").replace("\n", " ").strip()
    if not subject_text:
        raise EmailDeliveryError("email requires a non-empty 'subject'")
    body_text = (text or "").strip()
    body_html = (html or "").strip()
    if not body_text and not body_html:
        raise EmailDeliveryError("email requires text or html body content")
    reply_to_value = (reply_to or "").strip()
    if reply_to_value and "@" not in reply_to_value:
        raise EmailDeliveryError(f"email reply_to {reply_to_value!r} is not an address")
    return subject_text, body_text, body_html, reply_to_value


@dataclass(frozen=True)
class ResendSender:
    """A resolved Resend sender identity (key + verified from-address)."""

    api_key: str
    from_address: str
    reply_to: str | None


def resolve_tenant_resend_sender(
    session: Session, tenant_id: uuid.UUID | None
) -> ResendSender | None:
    """The tenant's full Resend sender identity, or None when the tenant
    (or a tenantless context) has no usable integration configured.

    Non-raising: callers that treat "unconfigured" as a normal state
    (onboarding email fallback chains) use this; callers that require a
    key use :func:`resend_api_key_for_tenant`.
    """
    if tenant_id is None:
        return None
    from backend.modules.tenants.secrets import get_secret

    api_key = get_secret(session, tenant_id=tenant_id, key=RESEND_API_KEY_SECRET)
    from_address = get_secret(session, tenant_id=tenant_id, key=RESEND_FROM_ADDRESS_SECRET)
    if not api_key or not from_address:
        return None
    reply_to = get_secret(session, tenant_id=tenant_id, key=RESEND_REPLY_TO_SECRET)
    return ResendSender(api_key=api_key, from_address=from_address, reply_to=reply_to or None)


def resend_api_key_for_tenant(session: Session, tenant_id: uuid.UUID | None) -> str:
    """Read the tenant's Resend API key from the encrypted secrets store.

    Raises :class:`EmailDeliveryError` when the caller has no tenant or the
    tenant has no key configured — email delivery is never attempted with a
    missing credential.
    """
    if tenant_id is None:
        raise EmailDeliveryError(
            "email delivery requires a tenant-scoped Resend API key and this context has no tenant"
        )
    from backend.modules.tenants.secrets import get_secret

    api_key = get_secret(session, tenant_id=tenant_id, key=RESEND_API_KEY_SECRET)
    if not api_key:
        raise EmailDeliveryError(f"tenant secret {RESEND_API_KEY_SECRET!r} is not configured")
    return api_key


def send_resend_email(
    *,
    api_key: str,
    from_address: str,
    to: Any,
    subject: str,
    text: str | None = None,
    html: str | None = None,
    reply_to: str | None = None,
) -> dict[str, Any]:
    """Validate and send one email through Resend with an explicit key.

    The shared transport for every sender identity: tenant-scoped
    integrations resolve their key via :func:`send_tenant_email`;
    platform-level auth/onboarding mail passes the env-configured key
    directly. Returns a ledger-ready result dict including the Resend
    message id. Raises :class:`EmailDeliveryError` with a categorical
    message on any missing field, transport failure, or non-2xx provider
    response — callers must treat that as a hard failure, never a silent
    success.
    """
    recipients = normalize_recipients(to)
    sender = (from_address or "").strip()
    if "@" not in sender:
        raise EmailDeliveryError("email requires a configured from_address")
    subject_text, body_text, body_html, reply_to_value = validate_message_fields(
        subject=subject, text=text, html=html, reply_to=reply_to
    )

    payload: dict[str, Any] = {
        "from": sender,
        "to": recipients,
        "subject": subject_text,
    }
    if body_text:
        payload["text"] = body_text
    if body_html:
        payload["html"] = body_html
    if reply_to_value:
        payload["reply_to"] = reply_to_value

    try:
        response = httpx.post(
            RESEND_API_URL,
            json=payload,
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=_SEND_TIMEOUT_SECONDS,
        )
    except httpx.HTTPError as exc:
        # Exception class name only — a stray exception message could echo
        # the Authorization header from a misconfigured transport. Mirrors
        # the webhook HttpxPoster's transport-failure handling.
        raise EmailDeliveryError(f"email delivery transport failed: {type(exc).__name__}") from exc
    if not 200 <= response.status_code < 300:
        # Provider response body only (never the request); bounded so a huge
        # or hostile upstream body cannot flood run records or API errors.
        detail = (response.text or "")[:300]
        raise EmailDeliveryError(
            f"email delivery failed with status {response.status_code}: {detail}"
        )
    try:
        body = response.json()
    except ValueError:
        body = {}
    message_id = str(body.get("id") or "") if isinstance(body, dict) else ""
    return {
        "provider": "resend",
        "provider_message_id": message_id or None,
        "status_code": response.status_code,
        "to": recipients,
        "subject": subject_text,
    }


def send_tenant_email(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    from_address: str,
    to: Any,
    subject: str,
    text: str | None = None,
    html: str | None = None,
    reply_to: str | None = None,
) -> dict[str, Any]:
    """Send one email through Resend using the tenant's API key.

    Same contract as :func:`send_resend_email`; the only addition is
    resolving the key from the encrypted tenant-secrets store.
    """
    return send_resend_email(
        api_key=resend_api_key_for_tenant(session, tenant_id),
        from_address=from_address,
        to=to,
        subject=subject,
        text=text,
        html=html,
        reply_to=reply_to,
    )


__all__ = [
    "EMAIL_PROVIDERS",
    "RESEND_API_KEY_SECRET",
    "RESEND_API_URL",
    "RESEND_FROM_ADDRESS_SECRET",
    "RESEND_REPLY_TO_SECRET",
    "EmailDeliveryError",
    "ResendSender",
    "is_email_shaped",
    "normalize_recipients",
    "resend_api_key_for_tenant",
    "resolve_tenant_resend_sender",
    "send_resend_email",
    "send_tenant_email",
    "validate_message_fields",
]
