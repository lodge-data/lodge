"""Outbound email via SMTP (Gmail App Password, or any SMTP relay).

The third email provider next to Resend (:mod:`email_sender`) and the
Gmail API connector (:mod:`gmail_sender`). Where the Gmail *API* path
needs a registered Google OAuth client and consent flow, this path
authenticates with a plain SMTP username + password — for gmail.com,
that is a 16-character **App Password** generated on the account's
security page (2-Step Verification required). No Cloud Console project,
no consent screen, no token refresh, no expiry.

Credentials are tenant-scoped secrets in the encrypted store, never in
adapter/node config:

* ``smtp.host``          default ``smtp.gmail.com``
* ``smtp.port``          default ``587`` (STARTTLS)
* ``smtp.username``      the mailbox, e.g. ``owner@gmail.com``
* ``smtp.password``      the App Password (spaces stripped)
* ``smtp.from_address``  optional; defaults to ``smtp.username``

Consumers select this path per send with ``provider: "smtp"`` (default
stays ``"resend"``), exactly like the gmail provider.
"""

from __future__ import annotations

import smtplib
import ssl
import uuid
from dataclasses import dataclass
from email.message import EmailMessage
from email.utils import make_msgid
from typing import Any

from sqlmodel import Session

from backend.modules.communications.email_sender import (
    EmailDeliveryError,
    normalize_recipients,
    validate_message_fields,
)

# Secret-store key names, not credentials.
SMTP_HOST_SECRET = "smtp.host"  # nosec B105
SMTP_PORT_SECRET = "smtp.port"  # nosec B105
SMTP_USERNAME_SECRET = "smtp.username"  # nosec B105
SMTP_PASSWORD_SECRET = "smtp.password"  # nosec B105
SMTP_FROM_ADDRESS_SECRET = "smtp.from_address"  # nosec B105

_DEFAULT_HOST = "smtp.gmail.com"
_DEFAULT_PORT = 587
_SEND_TIMEOUT_SECONDS = 15.0


@dataclass(frozen=True)
class SmtpSender:
    """A resolved SMTP sender identity."""

    host: str
    port: int
    username: str
    password: str
    from_address: str


def resolve_tenant_smtp_sender(
    session: Session, tenant_id: uuid.UUID | None
) -> SmtpSender | None:
    """The tenant's SMTP sender, or None when the required secrets
    (username + password) are not both configured.

    Non-raising, mirroring :func:`email_sender.resolve_tenant_resend_sender`
    so callers that treat "unconfigured" as a normal state can branch on
    None; the send path uses :func:`smtp_sender_for_tenant`, which raises.
    """
    if tenant_id is None:
        return None
    from backend.modules.tenants.secrets import get_secret

    username = (get_secret(session, tenant_id=tenant_id, key=SMTP_USERNAME_SECRET) or "").strip()
    password = get_secret(session, tenant_id=tenant_id, key=SMTP_PASSWORD_SECRET) or ""
    if not username or not password.strip():
        return None
    return _build_sender(session, tenant_id=tenant_id, username=username, password=password)


def smtp_sender_for_tenant(session: Session, tenant_id: uuid.UUID | None) -> SmtpSender:
    """Resolve the tenant's SMTP sender or raise.

    Raises :class:`EmailDeliveryError` when there is no tenant or the
    username/password secrets are missing — a send is never attempted
    with an incomplete credential.
    """
    if tenant_id is None:
        raise EmailDeliveryError(
            "SMTP email delivery requires a tenant-scoped credential and this "
            "context has no tenant"
        )
    from backend.modules.tenants.secrets import get_secret

    username = (get_secret(session, tenant_id=tenant_id, key=SMTP_USERNAME_SECRET) or "").strip()
    password = get_secret(session, tenant_id=tenant_id, key=SMTP_PASSWORD_SECRET) or ""
    if not username:
        raise EmailDeliveryError(f"tenant secret {SMTP_USERNAME_SECRET!r} is not configured")
    if not password.strip():
        raise EmailDeliveryError(f"tenant secret {SMTP_PASSWORD_SECRET!r} is not configured")
    return _build_sender(session, tenant_id=tenant_id, username=username, password=password)


def _build_sender(
    session: Session, *, tenant_id: uuid.UUID, username: str, password: str
) -> SmtpSender:
    from backend.modules.tenants.secrets import get_secret

    host = (get_secret(session, tenant_id=tenant_id, key=SMTP_HOST_SECRET) or "").strip()
    port = _parse_port(get_secret(session, tenant_id=tenant_id, key=SMTP_PORT_SECRET))
    from_address = (
        get_secret(session, tenant_id=tenant_id, key=SMTP_FROM_ADDRESS_SECRET) or ""
    ).strip()
    return SmtpSender(
        host=host or _DEFAULT_HOST,
        port=port,
        username=username,
        # App Passwords display in four space-separated groups; Google
        # accepts them either way, but stripping avoids a confusing
        # auth failure when the value is pasted with the spaces.
        password=password.replace(" ", ""),
        from_address=from_address or username,
    )


def _parse_port(raw: str | None) -> int:
    value = (raw or "").strip()
    if not value:
        return _DEFAULT_PORT
    try:
        port = int(value)
    except ValueError as exc:
        raise EmailDeliveryError(
            f"tenant secret {SMTP_PORT_SECRET!r} must be an integer port, got {value!r}"
        ) from exc
    if not 1 <= port <= 65535:
        raise EmailDeliveryError(
            f"tenant secret {SMTP_PORT_SECRET!r} must be a valid port (1-65535), got {port}"
        )
    return port


def send_smtp_email(
    *,
    sender: SmtpSender,
    to: Any,
    subject: str,
    text: str | None = None,
    html: str | None = None,
    reply_to: str | None = None,
) -> dict[str, Any]:
    """Validate and send one email over SMTP with STARTTLS.

    Same result contract as the other providers:
    ``{"status_code", "provider_message_id", ...}`` on success; every
    failure — validation, connection, auth, refused recipient — raises
    :class:`EmailDeliveryError` so a send never fails silently. Port 465
    uses implicit TLS (SMTPS); every other port negotiates STARTTLS.
    """
    recipients = normalize_recipients(to)
    subject_text, body_text, body_html, reply_to_value = validate_message_fields(
        subject=subject, text=text, html=html, reply_to=reply_to
    )
    if "@" not in sender.from_address:
        raise EmailDeliveryError("SMTP sender from_address is not an address")

    try:
        message = EmailMessage()
        message["From"] = sender.from_address
        message["To"] = ", ".join(recipients)
        message["Subject"] = subject_text
        if reply_to_value:
            message["Reply-To"] = reply_to_value
        message_id = make_msgid()
        message["Message-ID"] = message_id
        if body_text:
            message.set_content(body_text)
            if body_html:
                message.add_alternative(body_html, subtype="html")
        else:
            message.set_content(body_html, subtype="html")
    except ValueError as exc:
        # EmailMessage rejects CR/LF in headers — surface it as the same
        # categorical error every other validation failure raises.
        raise EmailDeliveryError(f"email message could not be assembled: {exc}") from exc

    context = ssl.create_default_context()
    # send_message returns {recipient: (code, msg)} for recipients the
    # server refused while accepting others; it only *raises*
    # SMTPRecipientsRefused when EVERY recipient is refused. A partial
    # refusal must not read as success — capture and fail on it.
    refused: dict[str, Any] = {}
    try:
        if sender.port == 465:
            with smtplib.SMTP_SSL(
                sender.host, sender.port, timeout=_SEND_TIMEOUT_SECONDS, context=context
            ) as client:
                client.login(sender.username, sender.password)
                refused = client.send_message(message, to_addrs=recipients)
        else:
            with smtplib.SMTP(sender.host, sender.port, timeout=_SEND_TIMEOUT_SECONDS) as client:
                client.ehlo()
                client.starttls(context=context)
                client.ehlo()
                client.login(sender.username, sender.password)
                refused = client.send_message(message, to_addrs=recipients)
    except smtplib.SMTPAuthenticationError as exc:
        # Auth failures are the common operator error (wrong / revoked App
        # Password, 2-Step turned off). The provider's code + message are
        # safe to surface; the password itself is never in them.
        raise EmailDeliveryError(
            f"SMTP authentication failed ({exc.smtp_code}) for {sender.username} on "
            f"{sender.host}: {_decode_smtp(exc.smtp_error)}. For gmail.com, confirm "
            "2-Step Verification is on and the App Password is current."
        ) from exc
    except smtplib.SMTPRecipientsRefused as exc:
        names = ", ".join(sorted(exc.recipients)) if exc.recipients else "all recipients"
        raise EmailDeliveryError(f"SMTP delivery refused for {names}") from exc
    except smtplib.SMTPException as exc:
        # Class name only for the generic bucket — an SMTP exception's
        # message can echo command text; keep credential material out.
        raise EmailDeliveryError(
            f"SMTP delivery failed on {sender.host}: {type(exc).__name__}"
        ) from exc
    except OSError as exc:
        # Connection-level (DNS, refused, timeout). Class name only.
        raise EmailDeliveryError(
            f"SMTP connection to {sender.host}:{sender.port} failed: {type(exc).__name__}"
        ) from exc

    if refused:
        # Some recipients accepted, some refused: not a silent success.
        names = ", ".join(sorted(refused))
        raise EmailDeliveryError(f"SMTP delivery refused for {names}")

    return {
        "provider": "smtp",
        # SMTP has no server-assigned id; the client Message-ID is the
        # traceable handle we control and stamp on the message.
        "provider_message_id": message_id,
        # 250 is the SMTP "requested action completed" reply; send_message
        # only returns normally when the server accepted the message.
        "status_code": 250,
        "to": recipients,
        "subject": subject_text,
    }


def send_tenant_smtp_email(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    to: Any,
    subject: str,
    text: str | None = None,
    html: str | None = None,
    reply_to: str | None = None,
) -> dict[str, Any]:
    """Send one email over SMTP using the tenant's stored credentials."""
    return send_smtp_email(
        sender=smtp_sender_for_tenant(session, tenant_id),
        to=to,
        subject=subject,
        text=text,
        html=html,
        reply_to=reply_to,
    )


def _decode_smtp(raw: bytes | str | None) -> str:
    if isinstance(raw, bytes):
        return raw.decode("utf-8", "replace")
    return str(raw or "")


__all__ = [
    "SMTP_FROM_ADDRESS_SECRET",
    "SMTP_HOST_SECRET",
    "SMTP_PASSWORD_SECRET",
    "SMTP_PORT_SECRET",
    "SMTP_USERNAME_SECRET",
    "SmtpSender",
    "resolve_tenant_smtp_sender",
    "send_smtp_email",
    "send_tenant_smtp_email",
    "smtp_sender_for_tenant",
]
