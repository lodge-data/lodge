"""Signed Twilio callbacks: replies, STOP/START consent, and status errors."""

import json
from urllib.parse import urlencode

import pytest
from fastapi import HTTPException
from sqlmodel import select

from backend.core.connectors.providers.twilio.client import (
    signature,
)
from backend.core.connectors.providers.twilio.optouts import (
    is_opted_out,
)
from backend.models.connectors.webhook_events import ConnectorWebhookEvent
from backend.tests.unit.misc.twilio_sms_test_helpers import (
    ORIGIN,
    RECIPIENT,
    SERVICE,
    SID,
    TOKEN,
    connection,
)


@pytest.fixture
def https_origin(monkeypatch):
    monkeypatch.setattr("backend.core.wopi.origin.public_origin", lambda: ORIGIN)


# Signed callbacks --------------------------------------------------------------


def callback(row, kind, params, token=TOKEN):
    url = f"{ORIGIN}/api/connectors/{row.id}/twilio/{kind}"
    return urlencode(params).encode(), signature(token, url, params)


def test_signed_stop_reply_is_honored_and_stored(db_session, project, https_origin):
    from backend.api.connectors.twilio import accept_twilio_callback

    row = connection(db_session, project)
    params = {
        "AccountSid": SID,
        "MessageSid": "SM" + "3" * 32,
        "MessagingServiceSid": SERVICE,
        "From": RECIPIENT,
        "To": "+15550000000",
        "Body": "Stop",
        "OptOutType": "STOP",
    }
    body, header = callback(row, "inbound", params)
    accept_twilio_callback(db_session, row.id, "inbound", body, header)
    assert is_opted_out(db_session, project.tenant_id, SERVICE, RECIPIENT)
    event = db_session.exec(select(ConnectorWebhookEvent)).one()
    assert json.loads(event.raw_body)["type"] == "message.inbound"
    # Twilio redelivery is idempotent.
    accept_twilio_callback(db_session, row.id, "inbound", body, header)
    assert len(db_session.exec(select(ConnectorWebhookEvent)).all()) == 1

    start = {**params, "MessageSid": "SM" + "4" * 32, "Body": "START", "OptOutType": "START"}
    body, header = callback(row, "inbound", start)
    accept_twilio_callback(db_session, row.id, "inbound", body, header)
    assert not is_opted_out(db_session, project.tenant_id, SERVICE, RECIPIENT)


@pytest.mark.parametrize("tamper", ["signature", "account", "sender", "connector_type"])
def test_callbacks_are_authenticated_before_storage(db_session, project, https_origin, tamper):
    from backend.api.connectors.twilio import accept_twilio_callback

    row = connection(db_session, project)
    params = {
        "AccountSid": SID,
        "MessageSid": "SM" + "5" * 32,
        "MessagingServiceSid": SERVICE,
        "MessageStatus": "delivered",
        "To": RECIPIENT,
    }
    token = TOKEN
    if tamper == "signature":
        token = "x" * 32
    elif tamper == "account":
        params["AccountSid"] = "AC" + "f" * 32
    elif tamper == "sender":
        params["MessagingServiceSid"] = "MG" + "f" * 32
    else:
        row.connector_type = "google_drive"
        db_session.add(row)
        db_session.commit()
    body, header = callback(row, "status", params, token)
    with pytest.raises(HTTPException) as caught:
        accept_twilio_callback(db_session, row.id, "status", body, header)
    assert caught.value.status_code == 403
    assert not db_session.exec(select(ConnectorWebhookEvent)).all()


def test_status_opt_out_error_marks_the_recipient(db_session, project, https_origin):
    from backend.api.connectors.twilio import accept_twilio_callback

    row = connection(db_session, project)
    params = {
        "AccountSid": SID,
        "MessageSid": "SM" + "6" * 32,
        "MessagingServiceSid": SERVICE,
        "MessageStatus": "failed",
        "ErrorCode": "21610",
        "To": RECIPIENT,
    }
    body, header = callback(row, "status", params)
    accept_twilio_callback(db_session, row.id, "status", body, header)
    assert is_opted_out(db_session, project.tenant_id, SERVICE, RECIPIENT)
