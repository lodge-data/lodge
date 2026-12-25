"""WhatsApp Cloud API callbacks: URL verification, incoming messages, delivery updates.

Meta verifies a callback URL with a GET carrying the connection's verify token
and echoes nothing unless Lodge returns ``hub.challenge``. Deliveries are JSON
POSTs signed with the Meta app secret over the raw body. A delivery is
authenticated before anything is stored; each message and status inside it
becomes its own event, and a STOP or START reply updates the opt-out ledger in
the same transaction, so it is honored even if later processing is delayed.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Iterator
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, BackgroundTasks, HTTPException, Query, Request, Response
from fastapi.responses import PlainTextResponse
from sqlalchemy.dialects.postgresql import insert
from sqlmodel import Session, col
from starlette.concurrency import run_in_threadpool

from backend.api.connectors.webhooks import read_bounded_body
from backend.core.connectors.providers.twilio.optouts import keyword_consent, record_consent
from backend.core.connectors.providers.whatsapp.client import (
    WhatsAppAccount,
    account,
    reported_phone,
    same_secret,
    valid_signature,
    verify_token,
)
from backend.core.connectors.security.accounts import load_connector_credentials
from backend.core.connectors.service_state import connection_in_service
from backend.core.connectors.webhooks.dispatch import dispatch_received_events
from backend.core.db.session import get_session
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import current_project_branch_id, visible_scoped_row_or_none
from backend.core.ontology.branch_visibility import is_main_owned
from backend.core.policies.project_policy import (
    ProjectPolicyError,
    ProjectPolicyOperation,
    enforce_project_policy,
)
from backend.models.connectors.configs import ConnectorConfig
from backend.models.connectors.webhook_events import ConnectorWebhookEvent
from backend.models.projects.projects import Project

router = APIRouter()

_REFUSED = "WhatsApp authentication failed"


def _connection(
    session: Session, connector_id: uuid.UUID
) -> tuple[ConnectorConfig, WhatsAppAccount]:
    """The in-service Main connection and its account, or 403 before anything else."""
    if current_project_branch_id() is not None:
        raise HTTPException(403, _REFUSED)
    connector = visible_scoped_row_or_none(session, ConnectorConfig, connector_id)
    if (
        connector is None
        or connector.connector_type != "whatsapp"
        or not connection_in_service(connector.status, connector.last_error_kind)
        or not is_main_owned(connector)
    ):
        raise HTTPException(403, _REFUSED)
    try:
        credentials = load_connector_credentials(session, connector, background=True)
        return connector, account(credentials, connector.config_json or {})
    except (ValueError, HTTPException):
        raise HTTPException(403, _REFUSED) from None


def _enforce_sync_policy(session: Session, connector: ConnectorConfig) -> None:
    project = session.get(Project, connector.project_id)
    if project is None or project.owner_id is None:
        raise HTTPException(403, "Connector project is unavailable")
    try:
        enforce_project_policy(
            session,
            project_id=connector.project_id,
            operation=ProjectPolicyOperation.WORKSPACE_SYNC,
            actor_id=project.owner_id,
        )
    except ProjectPolicyError:
        raise HTTPException(403, "Project policy blocks webhook ingestion") from None


def verify_whatsapp_callback(
    session: Session, connector_id: uuid.UUID, mode: str, token: str, challenge: str
) -> str:
    """The challenge to echo when Meta presents this connection's verify token."""
    connector, sender = _connection(session, connector_id)
    with tenant_scope(connector.tenant_id):
        expected = verify_token(sender.app_secret, connector.id)
        if mode != "subscribe" or not same_secret(expected, token) or not challenge:
            raise HTTPException(403, _REFUSED)
        _enforce_sync_policy(session, connector)
        return challenge


def _reply_text(message: dict[str, Any]) -> str | None:
    """What the person typed or tapped, for STOP/START detection."""
    kind = message.get("type")
    if kind == "text":
        text = _field(message, "text", "body")
    elif kind == "button":
        text = _field(message, "button", "text")
    elif kind == "interactive":
        reply = message.get("interactive")
        text = _field(reply, "button_reply", "title") if isinstance(reply, dict) else None
    else:
        text = None
    return text if isinstance(text, str) else None


def _field(container: dict[str, Any], name: str, key: str) -> Any:
    inner = container.get(name)
    return inner.get(key) if isinstance(inner, dict) else None


def _recipient(message: dict[str, Any]) -> str | None:
    """The sender's phone number, or Meta's user ID when it withheld the number."""
    try:
        return reported_phone(message.get("from"))
    except ValueError:
        user_id = message.get("from_user_id")
        return user_id if isinstance(user_id, str) and 0 < len(user_id) <= 32 else None


def _values_for(payload: Any, sender: WhatsAppAccount) -> Iterator[dict[str, Any]]:
    """Each ``messages`` change value addressed to this account and phone number.

    One Meta app can serve many accounts and numbers, so anything else in the
    delivery belongs to another connection and is skipped.
    """
    if not isinstance(payload, dict) or payload.get("object") != "whatsapp_business_account":
        raise HTTPException(400, "Invalid WhatsApp delivery")
    for entry in payload.get("entry") or []:
        if not isinstance(entry, dict) or str(entry.get("id")) != sender.business_account_id:
            continue
        for change in entry.get("changes") or []:
            if not isinstance(change, dict) or change.get("field") != "messages":
                continue
            value = change.get("value")
            if not isinstance(value, dict):
                continue
            metadata = value.get("metadata")
            if isinstance(metadata, dict) and (
                str(metadata.get("phone_number_id")) == sender.phone_number_id
            ):
                yield value


def _events(payload: Any, sender: WhatsAppAccount) -> list[tuple[str, str, dict[str, Any]]]:
    """``(event_id, type, data)`` for each message and status addressed to this number."""
    events = []
    for value in _values_for(payload, sender):
        contacts = {c.get("wa_id"): c for c in value.get("contacts") or [] if isinstance(c, dict)}
        for message in value.get("messages") or []:
            if isinstance(message, dict) and isinstance(message.get("id"), str):
                data = {**message, "phone_number_id": sender.phone_number_id}
                if message.get("from") in contacts:
                    data["contact"] = contacts[message["from"]]
                events.append((_event_id("inbound", message["id"]), "message.inbound", data))
        for status in value.get("statuses") or []:
            if isinstance(status, dict) and isinstance(status.get("id"), str):
                data = {**status, "phone_number_id": sender.phone_number_id}
                event_id = _event_id("status", status["id"], str(status.get("status")))
                events.append((event_id, "message.status", data))
    return events


def _event_id(*identity: str) -> str:
    return hashlib.sha256("\x1f".join(identity).encode()).hexdigest()


def accept_whatsapp_callback(
    session: Session, connector_id: uuid.UUID, body: bytes, signature: str
) -> None:
    connector, sender = _connection(session, connector_id)
    with tenant_scope(connector.tenant_id):
        if not valid_signature(sender.app_secret, body, signature):
            raise HTTPException(403, _REFUSED)
        try:
            payload = json.loads(body)
        except (UnicodeDecodeError, ValueError):
            raise HTTPException(400, "Invalid WhatsApp delivery") from None
        events = _events(payload, sender)
        _enforce_sync_policy(session, connector)
        now = datetime.now(timezone.utc)
        for event_id, kind, data in events:
            envelope = {"type": kind, "created": now.isoformat(), "data": data}
            stored = session.execute(
                insert(ConnectorWebhookEvent)
                .values(
                    connector_id=connector.id,
                    event_id=event_id,
                    project_id=connector.project_id,
                    tenant_id=connector.tenant_id,
                    raw_body=json.dumps(envelope, ensure_ascii=False),
                    received_at=now,
                )
                .on_conflict_do_nothing(index_elements=["connector_id", "event_id"])
                .returning(col(ConnectorWebhookEvent.event_id))
            ).scalar_one_or_none()
            # Only a message seen for the first time changes consent: Meta's signature
            # has no timestamp, so a retried or replayed old START must not undo a
            # later STOP.
            if kind == "message.inbound" and stored is not None:
                _record_keyword_consent(session, connector, sender, data)
        session.commit()


def _record_keyword_consent(
    session: Session, connector: ConnectorConfig, sender: WhatsAppAccount, data: dict[str, Any]
) -> None:
    text = _reply_text(data)
    consent = keyword_consent(None, text)
    recipient = _recipient(data)
    if consent is not None and recipient:
        record_consent(
            session,
            tenant_id=connector.tenant_id,
            connector_id=connector.id,
            sender=sender.sender,
            phone=recipient,
            opted_out=consent,
            reason=(text or "").strip().upper(),
        )


def _verify(connector_id: uuid.UUID, mode: str, token: str, challenge: str) -> str:
    with get_session() as session:
        return verify_whatsapp_callback(session, connector_id, mode, token, challenge)


def _accept(connector_id: uuid.UUID, body: bytes, signature: str) -> None:
    with get_session() as session:
        accept_whatsapp_callback(session, connector_id, body, signature)


@router.get("/{connector_id}/whatsapp/events", response_class=PlainTextResponse)
async def verify_whatsapp_events_url(
    connector_id: uuid.UUID,
    mode: str = Query("", alias="hub.mode"),
    token: str = Query("", alias="hub.verify_token"),
    challenge: str = Query("", alias="hub.challenge", pattern=r"^[A-Za-z0-9_-]{0,256}$"),
) -> PlainTextResponse:
    echoed = await run_in_threadpool(lambda: _verify(connector_id, mode, token, challenge))
    return PlainTextResponse(echoed)


@router.post("/{connector_id}/whatsapp/events")
async def receive_whatsapp_events(
    connector_id: uuid.UUID, request: Request, background_tasks: BackgroundTasks
) -> Response:
    body = await read_bounded_body(request)
    signature = request.headers.get("x-hub-signature-256", "")
    await run_in_threadpool(lambda: _accept(connector_id, body, signature))
    background_tasks.add_task(dispatch_received_events, connector_id)
    return Response(status_code=200)
