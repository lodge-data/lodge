"""Each push provider's own authentication protocol, behind one receipt path.

A verifier authenticates the raw delivery before anything is stored and
returns the event's stable identity, the exact event text to keep, and the
response body the provider requires as acknowledgement (``None`` for the
default JSON receipt).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from sqlmodel import Session

from backend.core.connectors.webhooks.signatures import event_identity, verify_webhook_signature
from backend.models.connectors.configs import ConnectorConfig


@dataclass(frozen=True)
class VerifiedWebhook:
    event_id: str
    raw_body: str
    acknowledgement: str | None = None


Verifier = Callable[
    [Session, ConnectorConfig, dict[str, Any], bytes, dict[str, str]], VerifiedWebhook
]


def _timestamped_hmac(header_name: str) -> Verifier:
    def verify(session, connector, credentials, body, headers) -> VerifiedWebhook:
        payload = verify_webhook_signature(
            body, headers.get(header_name, ""), credentials.get("webhook_signing_secret", "")
        )
        return VerifiedWebhook(event_identity(payload), body.decode("utf-8"))

    return verify


def _docusign(session, connector, credentials, body, headers) -> VerifiedWebhook:
    from backend.core.connectors.providers.docusign import connect

    keys = connect.hmac_keys(credentials.get(connect.HMAC_KEYS_CREDENTIAL))
    payload = connect.verify_connect(body, headers, keys)
    return VerifiedWebhook(connect.event_identity(payload), body.decode("utf-8"))


def _dropbox_sign(session, connector, credentials, body, headers) -> VerifiedWebhook:
    from backend.core.connectors.providers.dropbox_sign import callbacks

    payload, text = callbacks.verify_callback(body, headers, credentials.get("api_key", ""))
    return VerifiedWebhook(callbacks.event_identity(payload), text, callbacks.ACKNOWLEDGEMENT)


VERIFIERS: dict[str, Verifier] = {
    "paperless_parts": _timestamped_hmac("paperless-parts-signature"),
    "epicor": _timestamped_hmac("lodge-event-signature"),
    "docusign": _docusign,
    "dropbox_sign": _dropbox_sign,
}


def public_webhook_url(connector_id: Any) -> str | None:
    """The address a provider posts this connection's events to, or None when
    this Lodge is not on public HTTPS and no provider could reach it."""
    from backend.core.wopi.origin import public_origin

    origin = public_origin()
    if not origin.startswith("https://"):
        return None
    return f"{origin}/api/connectors/{connector_id}/webhook"


def verify_provider_webhook(
    session: Session,
    connector: ConnectorConfig,
    credentials: dict[str, Any],
    body: bytes,
    headers: dict[str, str],
) -> VerifiedWebhook:
    """Authenticate with the connector type's protocol; ``ValueError`` when it fails."""
    verifier = VERIFIERS.get(connector.connector_type)
    if verifier is None:
        raise ValueError("This connector type does not receive provider events")
    lowered = {name.lower(): value for name, value in headers.items()}
    return verifier(session, connector, credentials, body, lowered)
