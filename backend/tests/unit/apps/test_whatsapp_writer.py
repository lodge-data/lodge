"""WhatsApp sends: payloads, STOP refusal, Meta errors, and uncertain-delivery safety."""

import httpx
import pytest
from sqlmodel import select

from backend.core.connectors.providers.twilio.optouts import record_consent
from backend.core.connectors.writers import ConnectorWriteError, get_writer, write_record
from backend.models.connectors.writeback_receipts import ConnectorWritebackReceipt
from backend.tests.unit.apps.whatsapp_test_helpers import (
    ACCESS_TOKEN,
    PHONE_NUMBER_ID,
    RECIPIENT,
    SENDER,
    connection,
    context,
    graph_response,
)

ACCEPTED = {
    "messaging_product": "whatsapp",
    "contacts": [{"input": RECIPIENT, "wa_id": RECIPIENT[1:]}],
    "messages": [{"id": "wamid.SENT"}],
}


def send(session_factory, project, row, record, *, key, record_type="Message"):
    return write_record(
        get_writer("whatsapp"),
        context(session_factory, project, row),
        record_type=record_type,
        operation="create",
        record=record,
        key=key,
    )


@pytest.fixture
def meta(monkeypatch):
    """Record each Graph request and answer with the queued responses."""
    calls, answers = [], []

    def request(client, method, url, **kwargs):
        calls.append({"method": method, "url": url, **kwargs, "redirects": client.follow_redirects})
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(httpx.Client, "request", request)
    return calls, answers


def test_catalog_grants_replies_and_templates_separately():
    writer = get_writer("whatsapp")

    kinds = {kind.name: kind.operations for kind in writer.record_types}

    assert kinds == {"Message": ("create",), "TemplateMessage": ("create",)}


@pytest.mark.parametrize(
    "record_type, record",
    [
        ("Message", {"to": "5551234", "body": "Hi"}),
        ("Message", {"to": RECIPIENT, "body": "x" * 4097}),
        ("Message", {"to": RECIPIENT, "body": "  "}),
        ("Message", {"to": RECIPIENT, "body": "Hi", "template": "x"}),
        ("TemplateMessage", {"to": RECIPIENT, "template": "Bad Name", "language": "en_US"}),
        ("TemplateMessage", {"to": RECIPIENT, "template": "reminder", "language": "english"}),
        (
            "TemplateMessage",
            {"to": RECIPIENT, "template": "reminder", "language": "en_US", "parameters": [""]},
        ),
    ],
)
def test_invalid_messages_are_refused_before_sending(record_type, record):
    with pytest.raises(ConnectorWriteError):
        get_writer("whatsapp").validate(record_type, "create", record)


def test_reply_is_sent_from_the_connected_number(db_session, session_factory, project, meta):
    calls, answers = meta
    answers.append(graph_response(200, ACCEPTED))
    row = connection(db_session, project)

    result = send(
        session_factory,
        project,
        row,
        {"to": RECIPIENT, "body": "Your technician is on the way."},
        key="job-42",
    )

    assert result == {"id": "wamid.SENT", "wa_id": RECIPIENT[1:], "message_status": "accepted"}
    call = calls[0]
    assert call["url"] == f"https://graph.facebook.com/v27.0/{PHONE_NUMBER_ID}/messages"
    assert call["headers"]["Authorization"] == f"Bearer {ACCESS_TOKEN}"
    assert call["redirects"] is False
    assert call["json"]["text"] == {"body": "Your technician is on the way.", "preview_url": False}


def test_template_values_become_positional_body_parameters(
    db_session, session_factory, project, meta
):
    calls, answers = meta
    answers.append(graph_response(200, ACCEPTED))
    row = connection(db_session, project)

    send(
        session_factory,
        project,
        row,
        {
            "to": RECIPIENT,
            "template": "appointment_reminder",
            "language": "en_US",
            "parameters": ["Sheena", "3:00 PM"],
        },
        key="job-43",
        record_type="TemplateMessage",
    )

    assert calls[0]["json"]["template"] == {
        "name": "appointment_reminder",
        "language": {"code": "en_US"},
        "components": [
            {
                "type": "body",
                "parameters": [
                    {"type": "text", "text": "Sheena"},
                    {"type": "text", "text": "3:00 PM"},
                ],
            }
        ],
    }


def test_recipient_who_replied_stop_is_never_messaged(db_session, session_factory, project, meta):
    calls, _ = meta
    row = connection(db_session, project)
    record_consent(
        db_session,
        tenant_id=project.tenant_id,
        connector_id=row.id,
        sender=SENDER,
        phone=RECIPIENT,
        opted_out=True,
        reason="STOP",
    )
    db_session.commit()

    with pytest.raises(ConnectorWriteError, match="replied STOP"):
        send(
            session_factory,
            project,
            row,
            {"to": RECIPIENT, "body": "Hello"},
            key="job-44",
        )

    assert calls == []


def test_outside_window_refusal_explains_templates_and_allows_a_new_attempt(
    db_session, session_factory, project, meta
):
    _, answers = meta
    refusal = {"error": {"code": 131047, "message": "Re-engagement message"}}
    answers.append(graph_response(400, refusal))
    row = connection(db_session, project)

    with pytest.raises(ConnectorWriteError, match="template message"):
        send(
            session_factory,
            project,
            row,
            {"to": RECIPIENT, "body": "Hello"},
            key="job-45",
        )

    receipt = db_session.exec(select(ConnectorWritebackReceipt)).one()
    assert receipt.last_failure["dispatch_uncertain"] is False
    assert receipt.last_failure["meta_code"] == 131047


def test_uncertain_send_is_never_repeated_automatically(db_session, session_factory, project, meta):
    calls, answers = meta
    answers.append(httpx.ReadTimeout("no answer"))
    row = connection(db_session, project)

    def attempt():
        return send(session_factory, project, row, {"to": RECIPIENT, "body": "Hello"}, key="job-46")

    with pytest.raises(ConnectorWriteError, match="Check WhatsApp"):
        attempt()
    with pytest.raises(ConnectorWriteError, match="may have reached the provider"):
        attempt()

    assert len(calls) == 1


def test_connection_failure_is_known_unsent_and_can_be_retried(
    db_session, session_factory, project, meta
):
    calls, answers = meta
    answers.extend([httpx.ConnectError("refused"), graph_response(200, ACCEPTED)])
    row = connection(db_session, project)

    def attempt():
        return send(session_factory, project, row, {"to": RECIPIENT, "body": "Hello"}, key="job-47")

    with pytest.raises(ConnectorWriteError, match="nothing was sent"):
        attempt()
    result = attempt()

    assert result["id"] == "wamid.SENT"
    assert len(calls) == 2
