"""Shared rows and Meta responses for the WhatsApp tests."""

import hashlib
import hmac
import json

import httpx

from backend.core.connectors.security.crypto import encrypt_credentials
from backend.core.connectors.writers import WriteContext
from backend.models.connectors.configs import ConnectorConfig

PHONE_NUMBER_ID = "106540352242922"
WABA_ID = "102290129340398"
ACCESS_TOKEN = "EAAG-fixture-token"
APP_SECRET = "a" * 32
RECIPIENT = "+16505551234"
SENDER = f"whatsapp:{PHONE_NUMBER_ID}"
ORIGIN = "https://lodge.example"
CREDENTIALS = {"access_token": ACCESS_TOKEN, "app_secret": APP_SECRET}
CONFIG = {"phone_number_id": PHONE_NUMBER_ID, "business_account_id": WABA_ID}


def connection(db_session, project):
    row = ConnectorConfig(
        project_id=project.id,
        tenant_id=project.tenant_id,
        connector_type="whatsapp",
        display_name="WhatsApp",
        credentials_encrypted=encrypt_credentials(CREDENTIALS),
        config_json=dict(CONFIG),
        status="active",
    )
    db_session.add(row)
    db_session.commit()
    return row


def context(session_factory, project, row):
    return WriteContext(
        session_factory=session_factory,
        connector_id=row.id,
        project_id=project.id,
        tenant_id=project.tenant_id,
        actor_id=None,
        background=False,
    )


def sign(body: bytes, secret: str = APP_SECRET) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def delivery(*, messages=(), statuses=(), phone_number_id=PHONE_NUMBER_ID, waba_id=WABA_ID):
    value = {
        "messaging_product": "whatsapp",
        "metadata": {"display_phone_number": "15550783881", "phone_number_id": phone_number_id},
        "contacts": [{"profile": {"name": "Sheena Nelson"}, "wa_id": RECIPIENT[1:]}],
        "messages": list(messages),
        "statuses": list(statuses),
    }
    payload = {
        "object": "whatsapp_business_account",
        "entry": [{"id": waba_id, "changes": [{"field": "messages", "value": value}]}],
    }
    return json.dumps(payload).encode()


def text_message(message_id: str, body: str) -> dict:
    return {
        "from": RECIPIENT[1:],
        "id": message_id,
        "timestamp": "1749416383",
        "type": "text",
        "text": {"body": body},
    }


def graph_response(status: int, payload):
    request = httpx.Request("POST", "https://graph.facebook.com/v27.0/x")
    return httpx.Response(status, json=payload, request=request)
