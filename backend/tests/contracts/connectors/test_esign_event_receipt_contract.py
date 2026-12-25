"""DocuSign Connect and Dropbox Sign callbacks through the real receipt route and inbox."""

import base64
import hashlib
import hmac
import json
from unittest.mock import Mock

import httpx
import pytest
from fastapi import FastAPI
from sqlmodel import select

from backend.api.connectors import webhooks as api
from backend.core.connectors.providers.connection_access import (
    ConnectionUnavailable,
    open_connection,
)
from backend.core.connectors.providers.signed_documents import store_signed_pdf, stored_documents
from backend.core.connectors.security.crypto import encrypt_credentials
from backend.models.connectors.webhook_events import ConnectorWebhookEvent

pytestmark = pytest.mark.integration

ENVELOPE_ID = "aaaaaaaa-0000-0000-0000-000000000001"
CONNECT_EVENT = {
    "event": "envelope-completed",
    "retryCount": 0,
    "data": {"envelopeId": ENVELOPE_ID, "accountId": "x"},
}


@pytest.fixture
def receipt_app(db_session, session_factory, connector, monkeypatch):
    monkeypatch.setattr(api, "get_session", session_factory)
    monkeypatch.setattr(api, "dispatch_received_events", Mock())
    app = FastAPI()
    app.include_router(api.router, prefix="/connectors")

    def configure(connector_type, credentials):
        connector.connector_type = connector_type
        connector.config_json = {"webhook_enabled": True}
        connector.credentials_encrypted = encrypt_credentials(credentials)
        db_session.add(connector)
        db_session.commit()
        return app, connector

    return configure


async def post(app, connector_id, body, headers):
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        return await client.post(
            f"/connectors/{connector_id}/webhook", content=body, headers=headers
        )


def inbox(db_session, connector):
    return db_session.exec(
        select(ConnectorWebhookEvent).where(ConnectorWebhookEvent.connector_id == connector.id)
    ).all()


@pytest.mark.asyncio
async def test_docusign_connect_receipt_uses_connection_hmac_keys(receipt_app, db_session):
    app, connector = receipt_app(
        "docusign", {"refresh_token": "r", "connect_hmac_keys": "old new-key"}
    )
    body = json.dumps(CONNECT_EVENT).encode()
    signature = base64.b64encode(hmac.new(b"new-key", body, hashlib.sha256).digest()).decode()

    accepted = await post(app, connector.id, body, {"X-DocuSign-Signature-1": signature})
    redelivered = json.dumps({**CONNECT_EVENT, "retryCount": 2}).encode()
    resignature = base64.b64encode(
        hmac.new(b"new-key", redelivered, hashlib.sha256).digest()
    ).decode()
    again = await post(app, connector.id, redelivered, {"X-DocuSign-Signature-1": resignature})
    rejected = await post(app, connector.id, body, {"X-DocuSign-Signature-1": "forged"})

    assert accepted.status_code == 202, accepted.text
    assert again.json()["event_id"] == accepted.json()["event_id"]
    assert rejected.status_code == 401
    events = inbox(db_session, connector)
    assert len(events) == 1
    assert events[0].raw_body == body.decode()


@pytest.mark.asyncio
async def test_docusign_receipt_without_connect_keys_is_refused(receipt_app, db_session):
    app, connector = receipt_app("docusign", {"refresh_token": "r"})
    body = json.dumps(CONNECT_EVENT).encode()
    response = await post(app, connector.id, body, {"X-DocuSign-Signature-1": "x"})
    assert response.status_code == 401
    assert inbox(db_session, connector) == []


def dropbox_event(api_key, request_id="b" * 40):
    event_time, event_type = "1760870000", "signature_request_signed"
    return {
        "event": {
            "event_time": event_time,
            "event_type": event_type,
            "event_hash": hmac.new(
                api_key.encode(), f"{event_time}{event_type}".encode(), hashlib.sha256
            ).hexdigest(),
        },
        "signature_request": {"signature_request_id": request_id},
    }


@pytest.mark.asyncio
async def test_dropbox_sign_callback_is_acknowledged_in_provider_format(receipt_app, db_session):
    app, connector = receipt_app("dropbox_sign", {"api_key": "key-1"})
    text = json.dumps(dropbox_event("key-1"))
    files = {"json": (None, text)}
    request = httpx.Request("POST", "http://test", files=files)
    body = request.read()
    headers = {"Content-Type": request.headers["Content-Type"]}

    accepted = await post(app, connector.id, body, headers)
    forged_text = json.dumps(dropbox_event("wrong-key"))
    forged = httpx.Request("POST", "http://test", files={"json": (None, forged_text)})
    rejected = await post(
        app, connector.id, forged.read(), {"Content-Type": forged.headers["Content-Type"]}
    )

    assert accepted.status_code == 200
    assert accepted.text == "Hello API Event Received"
    assert rejected.status_code == 401
    events = inbox(db_session, connector)
    assert [event.raw_body for event in events] == [text]


@pytest.mark.asyncio
async def test_events_are_refused_while_disabled(receipt_app, db_session):
    app, connector = receipt_app("dropbox_sign", {"api_key": "key-1"})
    connector.config_json = {}
    db_session.add(connector)
    db_session.commit()
    text = json.dumps(dropbox_event("key-1"))
    response = await post(app, connector.id, text.encode(), {"Content-Type": "application/json"})
    assert response.status_code == 401


def test_signed_documents_are_kept_once_per_connection(
    db_session, session_factory, connector, monkeypatch, tmp_path
):
    from backend.config import settings

    monkeypatch.setattr(settings, "object_storage_local_root", str(tmp_path))
    file_id = store_signed_pdf(
        session_factory,
        connector,
        provider="docusign",
        record_id=ENVELOPE_ID,
        title="Appearance / agreement",
        data=b"%PDF-1.7 signed",
    )
    found = stored_documents(session_factory, connector, [ENVELOPE_ID, "other"])
    assert found == {ENVELOPE_ID: file_id}
    other = connector.model_copy(update={"id": connector.project_id})
    assert stored_documents(session_factory, other, [ENVELOPE_ID]) == {}


def test_connection_access_checks_type_project_and_status(db_session, session_factory, connector):
    connector.connector_type = "docusign"
    connector.credentials_encrypted = encrypt_credentials({"access_token": "t"})
    db_session.add(connector)
    db_session.commit()
    common = dict(
        connector_id=connector.id,
        project_id=connector.project_id,
        tenant_id=connector.tenant_id,
        actor_id=None,
        background=True,
        action="read",
    )
    grant = open_connection(session_factory, connector_type="docusign", **common)
    assert grant.credentials == {"access_token": "t"}
    with pytest.raises(ConnectionUnavailable):
        open_connection(session_factory, connector_type="dropbox_sign", **common)
    connector.status = "disconnected"
    db_session.add(connector)
    db_session.commit()
    with pytest.raises(ConnectionUnavailable):
        open_connection(session_factory, connector_type="docusign", **common)


def test_pasted_key_is_saved_on_the_connection(db_session, session_factory, connector):
    from backend.core.connectors.providers.connection_access import store_credential

    connector.connector_type = "docusign"
    connector.credentials_encrypted = encrypt_credentials({"access_token": "t"})
    db_session.add(connector)
    db_session.commit()
    store_credential(
        session_factory, connector, actor_id="someone", name="connect_hmac_keys", value="k1"
    )
    grant = open_connection(
        session_factory,
        connector_id=connector.id,
        project_id=connector.project_id,
        tenant_id=connector.tenant_id,
        connector_type="docusign",
        actor_id=None,
        background=True,
        action="read",
    )
    assert grant.credentials == {"access_token": "t", "connect_hmac_keys": "k1"}
    with pytest.raises(ConnectionUnavailable):
        store_credential(session_factory, connector, actor_id=None, name="x", value="y")


@pytest.mark.parametrize(
    ("origin", "expected"),
    [
        ("https://lodge.example.com/", "https://lodge.example.com/api/connectors/{id}/webhook"),
        ("http://localhost:5173", None),
    ],
)
def test_public_webhook_url_requires_https(monkeypatch, origin, expected):
    import uuid

    from backend.config import settings
    from backend.core.connectors.webhooks.verifiers import public_webhook_url

    monkeypatch.setattr(settings, "frontend_url", origin)
    connector_id = uuid.uuid4()
    url = public_webhook_url(connector_id)
    assert url == (expected.format(id=connector_id) if expected else None)
