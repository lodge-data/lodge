"""Account-scoped DocuSign eSignature REST requests."""

from __future__ import annotations

import re
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Callable
from urllib.parse import quote

from sqlmodel import Session

from backend.core.connectors.providers.connection_access import (
    ConnectionUnavailable,
    open_connection,
)
from backend.core.connectors.providers.http import ProviderError, json_body, send

PAGE_SIZE = 100
# Envelopes Lodge sends carry this custom field so an uncertain delivery can be
# found on retry instead of being sent to the signers a second time.
REQUEST_MARKER = "lodge_request_id"
MARKER_LOOKBACK = timedelta(days=30)
BASE_URI_RE = re.compile(r"https://[a-z0-9-]+(?:\.[a-z0-9-]+)*\.docusign\.net")
ACCOUNT_ID_RE = re.compile(r"[0-9a-fA-F-]{36}")
ENVELOPE_ID_RE = re.compile(r"[0-9a-fA-F-]{36}")
ENVELOPE_INCLUDE = "recipients,custom_fields"
CONNECT_EVENTS = (
    "envelope-sent",
    "envelope-delivered",
    "envelope-completed",
    "envelope-declined",
    "envelope-voided",
    "recipient-sent",
    "recipient-delivered",
    "recipient-completed",
    "recipient-declined",
    "recipient-autoresponded",
)


class DocuSignError(ProviderError):
    request_id_name = "docusign_trace_token"


def describe_error(body: Any) -> str:
    if not isinstance(body, dict):
        return ""
    return ": ".join(str(body[key]) for key in ("errorCode", "message") if body.get(key))


def account_binding(credentials: dict[str, Any]) -> tuple[str, str]:
    """The signing account's API base and ID, validated before any request."""
    base_uri = str(credentials.get("base_uri") or "").rstrip("/")
    account_id = str(credentials.get("account_id") or "")
    if not BASE_URI_RE.fullmatch(base_uri) or not ACCOUNT_ID_RE.fullmatch(account_id):
        raise DocuSignError("Reconnect DocuSign: the signing account binding is missing.")
    return f"{base_uri}/restapi/v2.1/accounts/{account_id}", account_id


def envelope_path(envelope_id: str) -> str:
    if not isinstance(envelope_id, str) or not ENVELOPE_ID_RE.fullmatch(envelope_id):
        raise DocuSignError("Choose a valid DocuSign envelope ID.")
    return f"envelopes/{quote(envelope_id, safe='')}"


class DocuSignClient:
    def __init__(
        self,
        *,
        session_factory: Callable[[], Session],
        connector_id: uuid.UUID,
        project_id: uuid.UUID,
        tenant_id: uuid.UUID | None,
        actor_id: uuid.UUID | str | None = None,
        background: bool = False,
        before_write: Callable[[], None] | None = None,
    ) -> None:
        self.session_factory = session_factory
        self.connector_id = connector_id
        self.project_id = project_id
        self.tenant_id = tenant_id
        self.actor_id = actor_id
        self.background = background
        self.before_write = before_write

    def authorization(self, action: str = "read") -> tuple[str, str, str]:
        """(API base, account ID, access token) after re-checking the grant."""
        try:
            grant = open_connection(
                self.session_factory,
                connector_id=self.connector_id,
                project_id=self.project_id,
                tenant_id=self.tenant_id,
                connector_type="docusign",
                actor_id=self.actor_id,
                background=self.background,
                action=action,
            )
        except ConnectionUnavailable as exc:
            raise DocuSignError(str(exc)) from exc
        base, account_id = account_binding(grant.credentials)
        token = grant.credentials.get("access_token")
        if not isinstance(token, str) or not token:
            raise DocuSignError("Reconnect DocuSign: the access token is missing.")
        return base, account_id, token

    def request(
        self,
        method: str,
        path: str,
        *,
        action: str = "read",
        params: dict[str, Any] | None = None,
        body: dict[str, Any] | None = None,
        accept: str = "application/json",
    ):
        base, _, token = self.authorization(action)
        if action != "read" and self.before_write is not None:
            self.before_write()
        return send(
            method,
            f"{base}/{path}",
            error_type=DocuSignError,
            provider="DocuSign",
            describe=describe_error,
            request_id_header="X-DocuSign-TraceToken",
            reset_header="X-RateLimit-Reset",
            headers={"Authorization": f"Bearer {token}", "Accept": accept},
            params=params,
            json=body,
        )

    def status_changes(self, from_date: str, start_position: int) -> dict[str, Any]:
        response = self.request(
            "GET",
            "envelopes",
            params={
                "from_date": from_date,
                "start_position": start_position,
                "count": PAGE_SIZE,
                "include": ENVELOPE_INCLUDE,
            },
        )
        page = json_body(response, DocuSignError, "DocuSign")
        envelopes = page.get("envelopes") if isinstance(page, dict) else None
        if envelopes is None:
            envelopes = []
        if not isinstance(envelopes, list) or any(
            not isinstance(row, dict) or not row.get("envelopeId") for row in envelopes
        ):
            raise DocuSignError("DocuSign returned malformed envelopes.", response=page)
        return {**page, "envelopes": envelopes}

    def envelope(self, envelope_id: str) -> dict[str, Any]:
        response = self.request(
            "GET", envelope_path(envelope_id), params={"include": ENVELOPE_INCLUDE}
        )
        data = json_body(response, DocuSignError, "DocuSign")
        if (
            not isinstance(data, dict)
            or str(data.get("envelopeId", "")).lower() != envelope_id.lower()
        ):
            raise DocuSignError("DocuSign returned a different envelope.", response=data)
        return data

    def combined_document(self, envelope_id: str) -> bytes:
        """Every document in the envelope plus the certificate of completion, as one PDF."""
        response = self.request(
            "GET",
            f"{envelope_path(envelope_id)}/documents/combined",
            params={"certificate": "true"},
            accept="application/pdf",
        )
        if not response.content.startswith(b"%PDF"):
            raise DocuSignError(
                "DocuSign did not return the signed PDF.", status_code=response.status_code
            )
        return response.content

    def find_sent(self, request_id: str, action: str) -> dict[str, Any] | None:
        """The envelope an earlier attempt of this request already sent, if any."""
        since = datetime.now(timezone.utc) - MARKER_LOOKBACK
        response = self.request(
            "GET",
            "envelopes",
            action=action,
            params={
                "from_date": since.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "custom_field": f"{REQUEST_MARKER}={request_id}",
                "count": 2,
            },
        )
        page = json_body(response, DocuSignError, "DocuSign")
        envelopes = (page.get("envelopes") if isinstance(page, dict) else None) or []
        if len(envelopes) > 1:
            raise DocuSignError(
                "DocuSign holds more than one envelope for this request; review them "
                "before sending again.",
                response=page,
            )
        return envelopes[0] if envelopes else None

    def send_envelope(self, body: dict[str, Any], action: str) -> dict[str, Any]:
        response = self.request("POST", "envelopes", action=action, body=body)
        data = json_body(response, DocuSignError, "DocuSign")
        if not isinstance(data, dict) or not data.get("envelopeId"):
            raise DocuSignError(
                "DocuSign did not confirm the envelope ID.",
                status_code=response.status_code,
                response=data,
                request_id=response.headers.get("X-DocuSign-TraceToken"),
            )
        return data

    def void_envelope(self, envelope_id: str, reason: str, action: str) -> dict[str, Any]:
        response = self.request(
            "PUT",
            envelope_path(envelope_id),
            action=action,
            body={"status": "voided", "voidedReason": reason},
        )
        data = json_body(response, DocuSignError, "DocuSign")
        return data if isinstance(data, dict) else {}

    def connect_listeners(self) -> list[str]:
        """The URLs this account's Connect configurations publish to."""
        data = json_body(self.request("GET", "connect"), DocuSignError, "DocuSign")
        configurations = data.get("configurations") if isinstance(data, dict) else None
        return [
            str(item.get("urlToPublishTo") or "")
            for item in (configurations if isinstance(configurations, list) else [])
            if isinstance(item, dict)
        ]

    def create_connect_listener(self, url: str) -> None:
        """Publish every envelope and recipient change on the account to ``url``."""
        self.request(
            "POST",
            "connect",
            body={
                "name": "Lodge",
                "configurationType": "custom",
                "urlToPublishTo": url,
                "allUsers": "true",
                "allowEnvelopePublish": "true",
                "enableLog": "true",
                "includeHMAC": "true",
                "requiresAcknowledgement": "true",
                "deliveryMode": "SIM",
                "events": list(CONNECT_EVENTS),
                "eventData": {"version": "restv2.1", "format": "json", "includeData": []},
            },
        )
