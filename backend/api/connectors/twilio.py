"""Twilio callbacks (replies and delivery status) and per-connection setup facts.

Twilio posts form-encoded requests signed with the sending account's auth
token over the exact URL it called. A request is authenticated before
anything is stored; an opt-out is recorded in the same transaction as the
event, so a STOP reply is honored even if later processing is delayed.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timezone
from typing import Literal
from urllib.parse import parse_qsl

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request, Response
from sqlalchemy.dialects.postgresql import insert
from sqlmodel import Session
from starlette.concurrency import run_in_threadpool

from backend.api.connectors.webhooks import read_bounded_body
from backend.core.connectors.providers.twilio.client import (
    OPTED_OUT_ERROR,
    normalize_phone,
    valid_signature,
)
from backend.core.connectors.providers.twilio.optouts import keyword_consent, record_consent
from backend.core.connectors.providers.twilio.senders import (
    SMS_CONNECTOR_TYPES,
    connection_sender,
)
from backend.core.connectors.security.accounts import load_connector_credentials
from backend.core.connectors.service_state import connection_in_service
from backend.core.connectors.webhooks.dispatch import dispatch_received_events
from backend.core.connectors.webhooks.urls import connector_callback_url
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

EMPTY_TWIML = '<?xml version="1.0" encoding="UTF-8"?><Response></Response>'
Kind = Literal["inbound", "status"]


def _form(body: bytes) -> dict[str, str]:
    try:
        pairs = parse_qsl(body.decode("utf-8"), keep_blank_values=True, strict_parsing=bool(body))
    except (UnicodeDecodeError, ValueError):
        raise HTTPException(400, "Invalid Twilio request") from None
    params = dict(pairs)
    if len(params) != len(pairs):
        raise HTTPException(400, "Invalid Twilio request")
    return params


def _event_id(kind: Kind, params: dict[str, str]) -> str:
    identity = [kind, params.get("MessageSid", ""), params.get("MessageStatus", "")]
    return hashlib.sha256("\x1f".join(identity).encode()).hexdigest()


def accept_twilio_callback(
    session: Session,
    connector_id: uuid.UUID,
    kind: Kind,
    body: bytes,
    signature: str,
) -> None:
    if current_project_branch_id() is not None:
        raise HTTPException(403, "Twilio authentication failed")
    connector = visible_scoped_row_or_none(session, ConnectorConfig, connector_id)
    url = connector_callback_url(connector_id, f"twilio/{kind}")
    if (
        connector is None
        or connector.connector_type not in SMS_CONNECTOR_TYPES
        or not connection_in_service(connector.status, connector.last_error_kind)
        or not is_main_owned(connector)
        or url is None
    ):
        raise HTTPException(403, "Twilio authentication failed")
    params = _form(body)
    with tenant_scope(connector.tenant_id):
        try:
            credentials = load_connector_credentials(session, connector, background=True)
            sender = connection_sender(session, connector, credentials)
        except (ValueError, HTTPException):
            raise HTTPException(403, "Twilio authentication failed") from None
        if (
            not valid_signature(sender.account.auth_token, url, params, signature)
            or params.get("AccountSid") != sender.account.account_sid
            or sender.sender
            not in (params.get("MessagingServiceSid"), params.get("To"), params.get("From"))
        ):
            raise HTTPException(403, "Twilio authentication failed")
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
        if kind == "inbound":
            # A reply: STOP/START (Advanced Opt-Out or the bare carrier keyword).
            recipient = params.get("From")
            consent = keyword_consent(params.get("OptOutType"), params.get("Body"))
            reason = params.get("OptOutType") or (params.get("Body") or "").strip().upper()
        else:
            # A delivery update: Twilio refusing because the person opted out.
            recipient = params.get("To")
            consent = True if params.get("ErrorCode") == str(OPTED_OUT_ERROR) else None
            reason = f"twilio_{OPTED_OUT_ERROR}"
        if consent is not None and recipient:
            record_consent(
                session,
                tenant_id=connector.tenant_id,
                connector_id=connector.id,
                sender=sender.sender,
                phone=normalize_phone(recipient),
                opted_out=consent,
                reason=reason,
            )
        envelope = {
            "type": f"message.{kind}",
            "created": datetime.now(timezone.utc).isoformat(),
            "data": params,
        }
        session.execute(
            insert(ConnectorWebhookEvent)
            .values(
                connector_id=connector.id,
                event_id=_event_id(kind, params),
                project_id=connector.project_id,
                tenant_id=connector.tenant_id,
                raw_body=json.dumps(envelope, ensure_ascii=False),
                received_at=datetime.now(timezone.utc),
            )
            .on_conflict_do_nothing(index_elements=["connector_id", "event_id"])
        )
        session.commit()


def _accept(connector_id: uuid.UUID, kind: Kind, body: bytes, signature: str) -> None:
    with get_session() as session:
        accept_twilio_callback(session, connector_id, kind, body, signature)


@router.post("/{connector_id}/twilio/{kind}")
async def receive_twilio_callback(
    connector_id: uuid.UUID, kind: Kind, request: Request, background_tasks: BackgroundTasks
) -> Response:
    body = await read_bounded_body(request)
    signature = request.headers.get("x-twilio-signature", "")
    await run_in_threadpool(lambda: _accept(connector_id, kind, body, signature))
    background_tasks.add_task(dispatch_received_events, connector_id)
    return Response(content=EMPTY_TWIML, media_type="text/xml")
