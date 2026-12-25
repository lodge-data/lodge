"""DocuSign, Dropbox Sign, and Google Calendar writers against recorded provider fixtures."""

import json
import uuid
from unittest.mock import Mock

import httpx
import pytest
import respx

from backend.core.connectors.providers.connection_access import (
    ConnectionGrant,
    ConnectionUnavailable,
)
from backend.core.connectors.providers.docusign.writeback import DocuSignWriter
from backend.core.connectors.providers.dropbox_sign.writeback import DropboxSignWriter
from backend.core.connectors.providers.google_calendar.writeback import GoogleCalendarWriter
from backend.core.connectors.writers import ConnectorWriteError, WriteContext

pytestmark = pytest.mark.unit

DS_BASE = "https://demo.docusign.net/restapi/v2.1/accounts/11111111-2222-3333-4444-555555555555"
DS_CREDENTIALS = {
    "access_token": "ds-token",
    "base_uri": "https://demo.docusign.net",
    "account_id": "11111111-2222-3333-4444-555555555555",
}
ENVELOPE_ID = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
SIGN_ID = "a" * 40
SIGN_API = "https://api.hellosign.com/v3"
CAL_API = "https://www.googleapis.com/calendar/v3"
REQUEST_ID = str(uuid.uuid4())


def context(before_write=None):
    return WriteContext(
        session_factory=Mock(),
        connector_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        actor_id=None,
        background=True,
        before_write=before_write,
    )


@pytest.fixture
def grant(monkeypatch):
    actions: list[str] = []

    def install(module: str, credentials: dict, config: dict | None = None):
        def fake_open(_factory, **kwargs):
            actions.append(kwargs["action"])
            return ConnectionGrant(credentials=credentials, config=config or {})

        monkeypatch.setattr(f"{module}.open_connection", fake_open)
        return actions

    return install


DS_MODULE = "backend.core.connectors.providers.docusign.client"
SIGN_MODULE = "backend.core.connectors.providers.dropbox_sign.client"
CAL_MODULE = "backend.core.connectors.providers.google_calendar.client"

ENVELOPE = {
    "templateId": "tmpl-1",
    "templateRoles": [
        {
            "roleName": "Athlete",
            "name": "Jordan",
            "email": "jordan@example.com",
            "tabValues": {"fee": 2500},
        }
    ],
}


# -- DocuSign ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("operation", "record", "message"),
    [
        ("create", {"templateRoles": ENVELOPE["templateRoles"]}, "templateId"),
        ("create", {"templateId": "t", "templateRoles": []}, "at least one recipient"),
        ("create", {"templateId": "t", "templateRoles": [{"roleName": "A"}]}, "roleName, name"),
        ("create", {**ENVELOPE, "status": "voided"}, "status must be"),
        ("create", {**ENVELOPE, "documents": []}, "Unsupported envelope fields"),
        (
            "create",
            {**ENVELOPE, "customFields": {"textCustomFields": [{"name": "lodge_request_id"}]}},
            "reserved",
        ),
        ("update", {"envelopeId": ENVELOPE_ID}, "voidedReason"),
        ("update", {"envelopeId": ENVELOPE_ID, "voidedReason": "x", "status": "voided"}, "only"),
    ],
)
def test_docusign_validate_rejects(operation, record, message):
    with pytest.raises(ConnectorWriteError, match=message):
        DocuSignWriter().validate("Envelope", operation, record)


def test_docusign_receipt_key_versions_void_by_envelope():
    writer = DocuSignWriter()
    assert (
        writer.receipt_key(
            record_type="Envelope", operation="create", record=ENVELOPE, target_key="t"
        )
        == "t"
    )
    assert (
        writer.receipt_key(
            record_type="Envelope",
            operation="update",
            record={"envelopeId": ENVELOPE_ID, "voidedReason": "x"},
            target_key="t",
        )
        == f"t:{ENVELOPE_ID}:void"
    )


@respx.mock
def test_docusign_create_sends_marked_envelope_with_tab_values(grant):
    actions = grant(DS_MODULE, DS_CREDENTIALS)
    before = Mock()
    respx.get(f"{DS_BASE}/envelopes").mock(return_value=httpx.Response(200, json={"envelopes": []}))
    sent = respx.post(f"{DS_BASE}/envelopes").mock(
        return_value=httpx.Response(
            201, json={"envelopeId": ENVELOPE_ID, "status": "sent", "statusDateTime": "now"}
        )
    )
    result = DocuSignWriter().write(
        context(before),
        record_type="Envelope",
        operation="create",
        record=ENVELOPE,
        request_id=REQUEST_ID,
    )
    assert result == {"envelopeId": ENVELOPE_ID, "status": "sent", "statusDateTime": "now"}
    body = json.loads(sent.calls.last.request.content)
    assert body["templateRoles"][0]["tabs"]["textTabs"] == [{"tabLabel": "fee", "value": "2500"}]
    assert "tabValues" not in body["templateRoles"][0]
    assert {
        "name": "lodge_request_id",
        "value": REQUEST_ID,
        "show": "false",
        "required": "false",
    } in body["customFields"]["textCustomFields"]
    lookup = respx.calls[0].request.url.params
    assert lookup["custom_field"] == f"lodge_request_id={REQUEST_ID}"
    assert set(actions) == {"docusign.Envelope.create"}
    assert before.call_count == 2


@respx.mock
def test_docusign_retry_returns_envelope_already_sent(grant):
    grant(DS_MODULE, DS_CREDENTIALS)
    respx.get(f"{DS_BASE}/envelopes").mock(
        return_value=httpx.Response(
            200, json={"envelopes": [{"envelopeId": ENVELOPE_ID, "status": "sent"}]}
        )
    )
    post = respx.post(f"{DS_BASE}/envelopes")
    result = DocuSignWriter().write(
        context(),
        record_type="Envelope",
        operation="create",
        record=ENVELOPE,
        request_id=REQUEST_ID,
    )
    assert result["envelopeId"] == ENVELOPE_ID
    assert not post.called


@respx.mock
def test_docusign_void_puts_reason(grant):
    grant(DS_MODULE, DS_CREDENTIALS)
    route = respx.put(f"{DS_BASE}/envelopes/{ENVELOPE_ID}").mock(
        return_value=httpx.Response(200, json={"envelopeId": ENVELOPE_ID})
    )
    result = DocuSignWriter().write(
        context(),
        record_type="Envelope",
        operation="update",
        record={"envelopeId": ENVELOPE_ID, "voidedReason": "Rescheduled"},
        request_id=REQUEST_ID,
    )
    assert result == {"envelopeId": ENVELOPE_ID, "status": "voided"}
    assert json.loads(route.calls.last.request.content) == {
        "status": "voided",
        "voidedReason": "Rescheduled",
    }


@respx.mock
def test_docusign_refusal_keeps_trace_token_and_response(grant):
    grant(DS_MODULE, DS_CREDENTIALS)
    body = {"errorCode": "ENVELOPE_CANNOT_VOID_INVALID_STATE", "message": "Only sent envelopes"}
    respx.put(f"{DS_BASE}/envelopes/{ENVELOPE_ID}").mock(
        return_value=httpx.Response(400, json=body, headers={"X-DocuSign-TraceToken": "trace-9"})
    )
    with pytest.raises(ConnectorWriteError) as raised:
        DocuSignWriter().write(
            context(),
            record_type="Envelope",
            operation="update",
            record={"envelopeId": ENVELOPE_ID, "voidedReason": "x"},
            request_id=REQUEST_ID,
        )
    assert raised.value.diagnostics()["docusign_trace_token"] == "trace-9"
    assert raised.value.response == body
    assert "ENVELOPE_CANNOT_VOID_INVALID_STATE" in str(raised.value)


@respx.mock
def test_docusign_rate_limit_is_reported_once_without_retry(grant):
    grant(DS_MODULE, DS_CREDENTIALS)
    route = respx.get(f"{DS_BASE}/envelopes").mock(
        return_value=httpx.Response(429, json={"errorCode": "HOURLY_APIINVOCATION_LIMIT_EXCEEDED"})
    )
    with pytest.raises(ConnectorWriteError) as raised:
        DocuSignWriter().write(
            context(),
            record_type="Envelope",
            operation="create",
            record=ENVELOPE,
            request_id=REQUEST_ID,
        )
    assert raised.value.status_code == 429
    assert route.call_count == 1


def test_docusign_cancelled_write_never_reaches_provider(grant):
    grant(DS_MODULE, DS_CREDENTIALS)
    before = Mock(side_effect=RuntimeError("Write cancelled before sending"))
    with respx.mock(assert_all_called=False) as mock:
        route = mock.route()
        with pytest.raises(RuntimeError, match="cancelled"):
            DocuSignWriter().write(
                context(before),
                record_type="Envelope",
                operation="create",
                record=ENVELOPE,
                request_id=REQUEST_ID,
            )
        assert not route.called


def test_docusign_unbound_account_is_refused(grant):
    grant(
        DS_MODULE, {"access_token": "x", "base_uri": "https://evil.example.com", "account_id": "1"}
    )
    with pytest.raises(ConnectorWriteError, match="Reconnect DocuSign"):
        DocuSignWriter().account_identity(context())


def test_unavailable_connection_becomes_write_error(monkeypatch):
    def refuse(*_args, **_kwargs):
        raise ConnectionUnavailable("This connection does not allow that action.")

    monkeypatch.setattr(f"{DS_MODULE}.open_connection", refuse)
    with pytest.raises(ConnectorWriteError, match="does not allow"):
        DocuSignWriter().account_identity(context())


# -- Dropbox Sign -----------------------------------------------------------

SIGN_REQUEST = {
    "template_ids": ["tmpl"],
    "signers": [{"role": "Athlete", "name": "Jordan", "email_address": "jordan@example.com"}],
}


@pytest.mark.parametrize(
    ("operation", "record", "message"),
    [
        ("create", {"signers": SIGN_REQUEST["signers"]}, "template"),
        ("create", {**SIGN_REQUEST, "signers": [{"role": "A"}]}, "role, name"),
        ("create", {**SIGN_REQUEST, "test_mode": True}, "connection setting"),
        ("create", {**SIGN_REQUEST, "metadata": {"lodge_request_id": "x"}}, "reserved"),
        ("create", {**SIGN_REQUEST, "metadata": {str(i): "v" for i in range(10)}}, "at most 9"),
        ("create", {**SIGN_REQUEST, "file_urls": ["x"]}, "Unsupported"),
        ("update", {"signature_request_id": SIGN_ID, "reason": "x"}, "only"),
    ],
)
def test_dropbox_sign_validate_rejects(operation, record, message):
    with pytest.raises(ConnectorWriteError, match=message):
        DropboxSignWriter().validate("SignatureRequest", operation, record)


@respx.mock
def test_dropbox_sign_create_uses_connection_test_mode_and_marker(grant):
    actions = grant(SIGN_MODULE, {"api_key": "key-1"}, {"test_mode": True})
    respx.get(f"{SIGN_API}/signature_request/list").mock(
        return_value=httpx.Response(
            200, json={"signature_requests": [], "list_info": {"num_pages": 0}}
        )
    )
    sent = respx.post(f"{SIGN_API}/signature_request/send_with_template").mock(
        return_value=httpx.Response(
            200, json={"signature_request": {"signature_request_id": SIGN_ID, "test_mode": True}}
        )
    )
    result = DropboxSignWriter().write(
        context(),
        record_type="SignatureRequest",
        operation="create",
        record=SIGN_REQUEST,
        request_id=REQUEST_ID,
    )
    assert result == {
        "signature_request_id": SIGN_ID,
        "status": "awaiting_signature",
        "test_mode": True,
    }
    body = json.loads(sent.calls.last.request.content)
    assert body["test_mode"] is True
    assert body["metadata"] == {"lodge_request_id": REQUEST_ID}
    assert sent.calls.last.request.headers["authorization"].startswith("Basic ")
    assert set(actions) == {"dropbox_sign.SignatureRequest.create"}


@respx.mock
def test_dropbox_sign_retry_returns_request_already_sent(grant):
    grant(SIGN_MODULE, {"api_key": "key-1"})
    respx.get(f"{SIGN_API}/signature_request/list").mock(
        return_value=httpx.Response(
            200,
            json={
                "signature_requests": [
                    {"signature_request_id": SIGN_ID, "metadata": {"lodge_request_id": REQUEST_ID}}
                ]
            },
        )
    )
    post = respx.post(f"{SIGN_API}/signature_request/send_with_template")
    result = DropboxSignWriter().write(
        context(),
        record_type="SignatureRequest",
        operation="create",
        record=SIGN_REQUEST,
        request_id=REQUEST_ID,
    )
    assert result["signature_request_id"] == SIGN_ID
    assert not post.called


@respx.mock
def test_dropbox_sign_cancel_and_refusal_details(grant):
    grant(SIGN_MODULE, {"api_key": "key-1"})
    respx.post(f"{SIGN_API}/signature_request/cancel/{SIGN_ID}").mock(
        return_value=httpx.Response(
            400,
            json={"error": {"error_name": "bad_request", "error_msg": "Request is complete"}},
            headers={"X-Request-Id": "req-7"},
        )
    )
    with pytest.raises(ConnectorWriteError) as raised:
        DropboxSignWriter().write(
            context(),
            record_type="SignatureRequest",
            operation="update",
            record={"signature_request_id": SIGN_ID},
            request_id=REQUEST_ID,
        )
    assert raised.value.diagnostics()["dropbox_sign_request_id"] == "req-7"
    assert "Request is complete" in str(raised.value)


@respx.mock
def test_dropbox_sign_cancel_confirms(grant):
    grant(SIGN_MODULE, {"api_key": "key-1"})
    respx.post(f"{SIGN_API}/signature_request/cancel/{SIGN_ID}").mock(
        return_value=httpx.Response(200)
    )
    result = DropboxSignWriter().write(
        context(),
        record_type="SignatureRequest",
        operation="update",
        record={"signature_request_id": SIGN_ID},
        request_id=REQUEST_ID,
    )
    assert result == {"signature_request_id": SIGN_ID, "status": "canceled"}


@respx.mock
def test_dropbox_sign_identity_is_the_account(grant):
    grant(SIGN_MODULE, {"api_key": "key-1"})
    respx.get(f"{SIGN_API}/account").mock(
        return_value=httpx.Response(200, json={"account": {"account_id": "acct-9"}})
    )
    assert DropboxSignWriter().account_identity(context()) == "acct-9"


# -- Google Calendar --------------------------------------------------------

EVENT = {
    "sendUpdates": "all",
    "summary": "Autograph signing",
    "start": {"dateTime": "2026-11-14T13:00:00-06:00"},
    "end": {"dateTime": "2026-11-14T15:00:00-06:00"},
    "attendees": [{"email": "jordan@example.com"}],
}
EVENT_ID = "abc123def"


@pytest.mark.parametrize(
    ("operation", "record", "message"),
    [
        ("create", {**EVENT, "sendUpdates": None}, "sendUpdates"),
        ("create", {key: v for key, v in EVENT.items() if key != "summary"}, "summary"),
        ("create", {**EVENT, "start": {"timeZone": "UTC"}}, "dateTime"),
        ("create", {**EVENT, "attendees": [{"displayName": "x"}]}, "email"),
        ("create", {**EVENT, "id": "x"}, "assigns id"),
        ("create", {**EVENT, "eventId": EVENT_ID}, "must not name"),
        ("update", {"sendUpdates": "none", "eventId": EVENT_ID, "summary": "x"}, "etag"),
        ("update", {"sendUpdates": "none", "eventId": EVENT_ID, "etag": '"1"'}, "at least one"),
        (
            "cancel",
            {"sendUpdates": "none", "eventId": EVENT_ID, "etag": '"1"', "summary": "x"},
            "only",
        ),
    ],
)
def test_calendar_validate_rejects(operation, record, message):
    with pytest.raises(ConnectorWriteError, match=message):
        GoogleCalendarWriter().validate("Event", operation, record)


def test_calendar_receipt_keys_include_etag():
    writer = GoogleCalendarWriter()
    record = {"eventId": EVENT_ID, "etag": '"7"', "sendUpdates": "none", "summary": "x"}
    assert (
        writer.receipt_key(record_type="Event", operation="create", record=EVENT, target_key="t")
        == "t"
    )
    assert (
        writer.receipt_key(record_type="Event", operation="update", record=record, target_key="t")
        == f't:{EVENT_ID}:"7":update'
    )
    assert writer.receipt_key(
        record_type="Event", operation="cancel", record=record, target_key="t"
    ).endswith(":cancel")


@respx.mock
def test_calendar_create_uses_receipt_event_id(grant):
    actions = grant(CAL_MODULE, {"access_token": "g-token"})
    route = respx.post(f"{CAL_API}/calendars/primary/events").mock(
        return_value=httpx.Response(
            200, json={"id": uuid.UUID(REQUEST_ID).hex, "etag": '"1"', "status": "confirmed"}
        )
    )
    result = GoogleCalendarWriter().write(
        context(), record_type="Event", operation="create", record=EVENT, request_id=REQUEST_ID
    )
    body = json.loads(route.calls.last.request.content)
    assert body["id"] == uuid.UUID(REQUEST_ID).hex
    assert "sendUpdates" not in body
    assert route.calls.last.request.url.params["sendUpdates"] == "all"
    assert result["calendarId"] == "primary"
    assert set(actions) == {"google_calendar.Event.create"}


@respx.mock
def test_calendar_create_replay_returns_existing_event(grant):
    grant(CAL_MODULE, {"access_token": "g-token"})
    event_id = uuid.UUID(REQUEST_ID).hex
    respx.post(f"{CAL_API}/calendars/primary/events").mock(
        return_value=httpx.Response(409, json={"error": {"code": 409, "message": "duplicate"}})
    )
    respx.get(f"{CAL_API}/calendars/primary/events/{event_id}").mock(
        return_value=httpx.Response(
            200, json={"id": event_id, "etag": '"1"', "status": "confirmed"}
        )
    )
    result = GoogleCalendarWriter().write(
        context(), record_type="Event", operation="create", record=EVENT, request_id=REQUEST_ID
    )
    assert result["id"] == event_id


@respx.mock
def test_calendar_update_sends_if_match_and_reports_conflict(grant):
    grant(CAL_MODULE, {"access_token": "g-token"})
    route = respx.patch(f"{CAL_API}/calendars/team%40example.com/events/{EVENT_ID}").mock(
        return_value=httpx.Response(
            412,
            json={
                "error": {
                    "code": 412,
                    "message": "Precondition Failed",
                    "errors": [{"reason": "conditionNotMet"}],
                }
            },
        )
    )
    respx.get(f"{CAL_API}/calendars/team%40example.com/events/{EVENT_ID}").mock(
        return_value=httpx.Response(
            200,
            json={"id": EVENT_ID, "etag": '"8"', "status": "confirmed", "location": "Main gym"},
        )
    )
    with pytest.raises(ConnectorWriteError, match="changed in Google Calendar") as raised:
        GoogleCalendarWriter().write(
            context(),
            record_type="Event",
            operation="update",
            record={
                "calendarId": "team@example.com",
                "eventId": EVENT_ID,
                "etag": '"7"',
                "sendUpdates": "none",
                "location": "Arena",
            },
            request_id=REQUEST_ID,
        )
    assert route.calls.last.request.headers["if-match"] == '"7"'
    assert json.loads(route.calls.last.request.content) == {"location": "Arena"}
    assert raised.value.diagnostics()["google_error_reasons"] == ["conditionNotMet"]
    assert raised.value.response["current_version"] == '"8"'
    assert raised.value.response["current_values"] == {"location": "Main gym"}


@respx.mock
@pytest.mark.parametrize("status", [204, 410])
def test_calendar_cancel_deletes_or_accepts_already_gone(grant, status):
    grant(CAL_MODULE, {"access_token": "g-token"})
    respx.delete(f"{CAL_API}/calendars/primary/events/{EVENT_ID}").mock(
        return_value=httpx.Response(status)
    )
    result = GoogleCalendarWriter().write(
        context(),
        record_type="Event",
        operation="cancel",
        record={"eventId": EVENT_ID, "etag": '"7"', "sendUpdates": "all"},
        request_id=REQUEST_ID,
    )
    assert result == {"id": EVENT_ID, "calendarId": "primary", "status": "cancelled"}


@respx.mock
def test_calendar_rate_limit_403_is_a_write_error(grant):
    grant(CAL_MODULE, {"access_token": "g-token"})
    respx.post(f"{CAL_API}/calendars/primary/events").mock(
        return_value=httpx.Response(
            403,
            json={
                "error": {
                    "message": "Rate Limit Exceeded",
                    "errors": [{"reason": "rateLimitExceeded"}],
                }
            },
        )
    )
    with pytest.raises(ConnectorWriteError) as raised:
        GoogleCalendarWriter().write(
            context(), record_type="Event", operation="create", record=EVENT, request_id=REQUEST_ID
        )
    assert raised.value.diagnostics()["google_error_reasons"] == ["rateLimitExceeded"]


def test_network_failure_is_retryable_write_error(grant):
    grant(CAL_MODULE, {"access_token": "g-token"})
    with respx.mock as mock:
        mock.post(f"{CAL_API}/calendars/primary/events").mock(
            side_effect=httpx.ConnectTimeout("slow")
        )
        with pytest.raises(ConnectorWriteError, match="retried safely"):
            GoogleCalendarWriter().write(
                context(),
                record_type="Event",
                operation="create",
                record=EVENT,
                request_id=REQUEST_ID,
            )
