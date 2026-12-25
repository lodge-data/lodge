"""WhatsApp callbacks: URL verification, signed deliveries, and STOP/START consent."""

import json

import pytest
from fastapi import HTTPException
from sqlmodel import select

from backend.api.connectors.whatsapp import (
    accept_whatsapp_callback,
    verify_whatsapp_callback,
)
from backend.core.connectors.providers.twilio.optouts import is_opted_out
from backend.core.connectors.providers.whatsapp.client import verify_token
from backend.models.connectors.webhook_events import ConnectorWebhookEvent
from backend.tests.unit.apps.whatsapp_test_helpers import (
    APP_SECRET,
    RECIPIENT,
    SENDER,
    connection,
    delivery,
    sign,
    text_message,
)


def events(db_session):
    return db_session.exec(select(ConnectorWebhookEvent)).all()


def test_meta_url_verification_echoes_the_challenge(db_session, project):
    row = connection(db_session, project)
    token = verify_token(APP_SECRET, row.id)

    echoed = verify_whatsapp_callback(db_session, row.id, "subscribe", token, "1158201444")

    assert echoed == "1158201444"


@pytest.mark.parametrize(
    "mode, token",
    [("subscribe", "wrong-token"), ("subscribe", "t\u00f6ken\ud800"), ("unsubscribe", None)],
)
def test_meta_url_verification_refuses_wrong_token_or_mode(db_session, project, mode, token):
    row = connection(db_session, project)
    token = token or verify_token(APP_SECRET, row.id)

    with pytest.raises(HTTPException) as caught:
        verify_whatsapp_callback(db_session, row.id, mode, token, "1158201444")

    assert caught.value.status_code == 403


def test_signed_stop_reply_is_honored_stored_and_replay_safe(db_session, project):
    row = connection(db_session, project)
    body = delivery(messages=[text_message("wamid.STOP1", " stop ")])

    accept_whatsapp_callback(db_session, row.id, body, sign(body))
    accept_whatsapp_callback(db_session, row.id, body, sign(body))

    assert is_opted_out(db_session, project.tenant_id, SENDER, RECIPIENT)
    stored = events(db_session)
    assert len(stored) == 1
    envelope = json.loads(stored[0].raw_body)
    assert envelope["type"] == "message.inbound"
    assert envelope["data"]["contact"]["profile"]["name"] == "Sheena Nelson"


def test_replayed_start_never_undoes_a_later_stop(db_session, project):
    row = connection(db_session, project)
    start = delivery(messages=[text_message("wamid.START3", "START")])
    stop = delivery(messages=[text_message("wamid.STOP3", "STOP")])

    accept_whatsapp_callback(db_session, row.id, start, sign(start))
    accept_whatsapp_callback(db_session, row.id, stop, sign(stop))
    accept_whatsapp_callback(db_session, row.id, start, sign(start))

    assert is_opted_out(db_session, project.tenant_id, SENDER, RECIPIENT)


def test_non_ascii_signature_is_refused_not_crashed(db_session, project):
    row = connection(db_session, project)
    body = delivery(messages=[text_message("wamid.X", "STOP")])

    with pytest.raises(HTTPException) as caught:
        accept_whatsapp_callback(db_session, row.id, body, "sha256=\u00e9\u00e9")

    assert caught.value.status_code == 403
    assert events(db_session) == []


def test_unexpected_message_shapes_are_stored_without_consent_changes(db_session, project):
    row = connection(db_session, project)
    odd = [
        {"from": RECIPIENT[1:], "id": "wamid.O1", "type": "text", "text": "STOP"},
        {"from": RECIPIENT[1:], "id": "wamid.O2", "type": "text", "text": {"body": 7}},
        {"from": RECIPIENT[1:], "id": "wamid.O3", "type": "interactive", "interactive": []},
    ]
    body = delivery(messages=odd)

    accept_whatsapp_callback(db_session, row.id, body, sign(body))

    assert len(events(db_session)) == 3
    assert not is_opted_out(db_session, project.tenant_id, SENDER, RECIPIENT)


def test_start_reply_clears_an_earlier_stop(db_session, project):
    row = connection(db_session, project)
    stop = delivery(messages=[text_message("wamid.STOP2", "STOP")])
    start = delivery(messages=[text_message("wamid.START2", "START")])

    accept_whatsapp_callback(db_session, row.id, stop, sign(stop))
    accept_whatsapp_callback(db_session, row.id, start, sign(start))

    assert not is_opted_out(db_session, project.tenant_id, SENDER, RECIPIENT)


def test_one_delivery_becomes_one_event_per_message_and_status(db_session, project):
    row = connection(db_session, project)
    body = delivery(
        messages=[text_message("wamid.A", "Is 3pm OK?"), text_message("wamid.B", "Thanks")],
        statuses=[
            {"id": "wamid.OUT", "status": "delivered", "recipient_id": RECIPIENT[1:]},
            {"id": "wamid.OUT", "status": "read", "recipient_id": RECIPIENT[1:]},
        ],
    )

    accept_whatsapp_callback(db_session, row.id, body, sign(body))

    kinds = sorted(json.loads(e.raw_body)["type"] for e in events(db_session))
    assert kinds == ["message.inbound"] * 2 + ["message.status"] * 2
    assert not is_opted_out(db_session, project.tenant_id, SENDER, RECIPIENT)


def test_messages_for_another_number_on_the_same_app_are_not_stored(db_session, project):
    row = connection(db_session, project)
    body = delivery(messages=[text_message("wamid.C", "STOP")], phone_number_id="999")

    accept_whatsapp_callback(db_session, row.id, body, sign(body))

    assert events(db_session) == []
    assert not is_opted_out(db_session, project.tenant_id, SENDER, RECIPIENT)


@pytest.mark.parametrize("tamper", ["signature", "connector_type", "body"])
def test_deliveries_are_authenticated_before_storage(db_session, project, tamper):
    row = connection(db_session, project)
    body = delivery(messages=[text_message("wamid.D", "STOP")])
    header = sign(body)
    if tamper == "signature":
        header = sign(body, "b" * 32)
    elif tamper == "body":
        body = body.replace(b"STOP", b"OKAY")
    else:
        row.connector_type = "twilio"
        db_session.add(row)
        db_session.commit()

    with pytest.raises(HTTPException) as caught:
        accept_whatsapp_callback(db_session, row.id, body, header)

    assert caught.value.status_code == 403
    assert events(db_session) == []
    assert not is_opted_out(db_session, project.tenant_id, SENDER, RECIPIENT)
