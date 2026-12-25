"""Outbound email through a connected Gmail account.

The second email provider next to Resend (:mod:`email_sender`). Where
Resend sends from a tenant-verified domain with an API key, Gmail sends
AS a real mailbox the operator connected through the existing Gmail
connector OAuth flow (``gmail.send`` scope). Credentials therefore live
on the project's ``ConnectorConfig`` row — encrypted, refresh-token
based — never in adapter/node config.

Consumers pick the provider per send: the ontology operation ``email``
adapter and the managed-pipeline email writeback both accept
``provider: "gmail"`` (default stays ``"resend"``) plus an optional
``connector_id`` when a project has more than one Gmail connector.
"""

from __future__ import annotations

import base64
import uuid
from email.message import EmailMessage
from typing import Any

import httpx
from sqlmodel import Session, col, select

from backend.core.connectors.oauth.flow import (
    OAuthFlowError,
    access_token_from_credentials,
)
from backend.core.connectors.oauth.providers import GMAIL_OAUTH
from backend.core.connectors.security.accounts import load_connector_credentials
from backend.core.connectors.service_state import connection_in_service, in_service_clause
from backend.core.ontology.branch_visibility import is_main_owned, main_owned_clause
from backend.models.connectors.configs import ConnectorConfig
from backend.modules.communications.email_sender import (
    EmailDeliveryError,
    normalize_recipients,
    validate_message_fields,
)

_GMAIL_SEND_URL = "https://gmail.googleapis.com/gmail/v1/users/me/messages/send"
_GMAIL_PROFILE_URL = "https://gmail.googleapis.com/gmail/v1/users/me/profile"
# Matches the sibling Resend transport timeout.
_SEND_TIMEOUT_SECONDS = 10.0


def resolve_gmail_connector(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    connector_id: uuid.UUID | None = None,
    main_only: bool = False,
) -> ConnectorConfig:
    """The project's Gmail connector to send through.

    An explicit ``connector_id`` must reference a Gmail connector inside
    the same project (and tenant); without one, exactly one active Gmail
    connector must exist in the project — zero or several is an error
    that names the fix rather than picking silently.
    """
    if connector_id is not None:
        connector = session.get(ConnectorConfig, connector_id)
        if (
            connector is None
            or connector.project_id != project_id
            or connector.tenant_id != tenant_id
            or (main_only and not is_main_owned(connector, session))
            or connector.connector_type != "gmail"
        ):
            raise EmailDeliveryError(
                "connector_id does not reference a Gmail connector in this project"
            )
        # A paused, disconnected or error-held connector must be as inert for
        # sending as it is for syncing - disabling in-app does not revoke
        # the Google grant, so this gate is the only off switch.
        if not connection_in_service(connector.status, connector.last_error_kind):
            raise EmailDeliveryError(
                f"Gmail connector {connector.display_name or connector.id} is "
                f"{connector.status}, not active"
            )
        return connector
    stmt = select(ConnectorConfig).where(
        ConnectorConfig.project_id == project_id,
        ConnectorConfig.connector_type == "gmail",
        in_service_clause(),
        col(ConnectorConfig.tenant_id).is_(None)
        if tenant_id is None
        else ConnectorConfig.tenant_id == tenant_id,
    )
    if main_only:
        stmt = stmt.where(main_owned_clause(ConnectorConfig))
    connectors = list(session.exec(stmt).all())
    if not connectors:
        raise EmailDeliveryError(
            "no active Gmail connector in this project - connect a Gmail account "
            "or use provider 'resend'"
        )
    if len(connectors) > 1:
        raise EmailDeliveryError(
            "multiple Gmail connectors in this project - set connector_id to pick "
            "the sending account"
        )
    return connectors[0]


def send_gmail_email(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    connector_id: uuid.UUID | None = None,
    to: Any,
    subject: str,
    text: str | None = None,
    html: str | None = None,
    reply_to: str | None = None,
    thread_id: str | None = None,
    in_reply_to: str | None = None,
    references: str | None = None,
    message_id: str | None = None,
    actor_id: uuid.UUID | None = None,
    background: bool = False,
) -> dict[str, Any]:
    """Send one email as the project's connected Gmail account.

    Same result contract as :func:`email_sender.send_resend_email`:
    ``{"status_code", "provider_message_id", "provider_thread_id"}`` on
    success, and every
    failure - validation, token refresh, provider - raises
    :class:`EmailDeliveryError` so no send fails silently. Gmail always
    stamps the authenticated mailbox as the From address; there is no
    from_address knob on this provider.
    """
    clean_thread_id = _clean_header_token(thread_id, field="thread_id")
    raw = build_gmail_raw_message(
        to=to,
        subject=subject,
        text=text,
        html=html,
        reply_to=reply_to,
        in_reply_to=in_reply_to,
        references=references,
        message_id=message_id,
    )
    connector = resolve_gmail_connector(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        connector_id=connector_id,
    )
    access_token = _access_token_for_connector(
        session, connector, actor_id=actor_id, background=background
    )
    response = post_gmail_message(access_token, raw, thread_id=clean_thread_id)
    if response.status_code == 401:
        from backend.core.connectors.security.step_tokens import record_rejected_token

        record_rejected_token(connector, access_token)
    return gmail_send_result(response, connector.display_name or str(connector.id))


def _clean_header_token(value: str | None, *, field: str) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    if "\r" in cleaned or "\n" in cleaned:
        raise EmailDeliveryError(f"{field} cannot contain line breaks")
    return cleaned


def build_gmail_raw_message(
    *,
    to: Any,
    subject: str,
    text: str | None,
    html: str | None,
    reply_to: str | None,
    in_reply_to: str | None = None,
    references: str | None = None,
    message_id: str | None = None,
) -> str:
    """The validated message, base64url-encoded as Gmail's ``raw`` field.

    Validation runs before any credential is touched, so a bad message never
    refreshes a token or reaches the provider.
    """
    recipients = normalize_recipients(to)
    subject_text, body_text, body_html, reply_to_value = validate_message_fields(
        subject=subject, text=text, html=html, reply_to=reply_to
    )
    in_reply_to_val = _clean_header_token(in_reply_to, field="in_reply_to")
    references_val = _clean_header_token(references, field="references") or in_reply_to_val
    message_id_val = _clean_header_token(message_id, field="message_id")
    # EmailMessage refuses CR/LF in header values; surface that as the
    # same categorical error every other validation failure raises so
    # the run fails identically across providers.
    try:
        message = EmailMessage()
        message["To"] = ", ".join(recipients)
        message["Subject"] = subject_text
        if reply_to_value:
            message["Reply-To"] = reply_to_value
        if message_id_val:
            message["Message-ID"] = message_id_val
        if in_reply_to_val:
            message["In-Reply-To"] = in_reply_to_val
        if references_val:
            message["References"] = references_val
        if body_text:
            message.set_content(body_text)
            if body_html:
                message.add_alternative(body_html, subtype="html")
        else:
            message.set_content(body_html, subtype="html")
        return base64.urlsafe_b64encode(message.as_bytes()).decode("ascii")
    except ValueError as exc:
        raise EmailDeliveryError(f"email message could not be assembled: {exc}") from exc


def post_gmail_message(
    access_token: str, raw: str, *, thread_id: str | None = None
) -> httpx.Response:
    """POST one raw message to Gmail as the token's mailbox."""
    payload: dict[str, Any] = {"raw": raw}
    if thread_id:
        payload["threadId"] = thread_id
    try:
        return httpx.post(
            _GMAIL_SEND_URL,
            headers={"Authorization": f"Bearer {access_token}"},
            json=payload,
            timeout=_SEND_TIMEOUT_SECONDS,
        )
    except httpx.HTTPError as exc:
        # Exception class name only - a stray exception message could echo
        # the Authorization header. Mirrors send_resend_email.
        raise EmailDeliveryError(f"email delivery transport failed: {type(exc).__name__}") from exc


def gmail_send_result(response: httpx.Response, label: str) -> dict[str, Any]:
    """The shared email result contract, or :class:`EmailDeliveryError`."""
    if response.status_code < 200 or response.status_code >= 300:
        raise EmailDeliveryError(_gmail_send_error(response, label))
    payload = response.json() if response.content else {}
    return {
        "provider": "gmail",
        "status_code": response.status_code,
        "provider_message_id": payload.get("id"),
        # The thread, not just the message. A reply lands as another message
        # in this same thread, so this is the only field that can join an
        # inbound thread back to the draft that started it.
        "provider_thread_id": payload.get("threadId"),
    }


def gmail_mailbox_address(access_token: str) -> str:
    """The address Google reports for the token's mailbox.

    Gmail stamps this address as From on every send, so it is what a preview
    must show. Needs a read scope, which every Gmail connector login holds.
    """
    try:
        response = httpx.get(
            _GMAIL_PROFILE_URL,
            headers={"Authorization": f"Bearer {access_token}"},
            timeout=_SEND_TIMEOUT_SECONDS,
        )
    except httpx.HTTPError as exc:
        raise EmailDeliveryError(f"Gmail profile lookup failed: {type(exc).__name__}") from exc
    if response.status_code != 200:
        raise EmailDeliveryError(
            f"Gmail profile lookup failed ({response.status_code}) - reconnect the Gmail login"
        )
    address = response.json().get("emailAddress")
    if not isinstance(address, str) or "@" not in address:
        raise EmailDeliveryError("Gmail did not report a mailbox address for this login")
    return address


def _access_token_for_connector(
    session: Session,
    connector: ConnectorConfig,
    *,
    actor_id: uuid.UUID | None = None,
    background: bool = False,
) -> str:
    """A usable access token via the shared OAuth refresh ladder,
    mapped onto the email error contract."""
    from fastapi import HTTPException

    try:
        credentials = load_connector_credentials(
            session, connector, actor_id=actor_id, action="gmail.send", background=background
        )
    except HTTPException as exc:
        raise EmailDeliveryError(str(exc.detail)) from exc
    try:
        if connector.account_id:
            from backend.core.connectors.oauth.account_tokens import credential_reader
            from backend.core.db.session import get_session

            current = credential_reader(
                get_session,
                connector,
                credentials,
                connector.config_json or {},
                action="gmail.send",
            )()
            return str(current["access_token"])
        return access_token_from_credentials(GMAIL_OAUTH, credentials)
    except OAuthFlowError as exc:
        raise EmailDeliveryError(
            f"Gmail credentials unusable for connector "
            f"{connector.display_name or connector.id} - reconnect the account ({exc})"
        ) from exc


def _gmail_send_error(response: httpx.Response, label: str) -> str:
    detail = ""
    try:
        body = response.json()
        detail = str((body.get("error") or {}).get("message") or "")
    except ValueError:
        detail = response.text[:200]
    if response.status_code == 403 and "scope" in detail.lower():
        return (
            f"Gmail account {label!r} lacks the send permission - allow sending on "
            "the Gmail connection to grant it"
        )
    return f"Gmail send failed ({response.status_code}) via {label!r}: {detail or 'no detail'}"


__all__ = [
    "build_gmail_raw_message",
    "gmail_mailbox_address",
    "gmail_send_result",
    "post_gmail_message",
    "resolve_gmail_connector",
    "send_gmail_email",
]
