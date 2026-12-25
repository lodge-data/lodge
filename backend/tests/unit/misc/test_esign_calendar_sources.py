"""E-signature and calendar reads, provider event authentication, and error taxonomy."""

import base64
import hashlib
import hmac
import json
import uuid
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest
import respx

from backend.core.connectors.providers.connection_access import ConnectionGrant
from backend.core.connectors.providers.docusign import connect
from backend.core.connectors.providers.docusign.client import DocuSignError
from backend.core.connectors.providers.dropbox_sign import callbacks
from backend.core.connectors.providers.google_calendar.client import GoogleCalendarError
from backend.core.connectors.sources.base import SyncMode
from backend.core.connectors.sources.docusign import DocuSignSource
from backend.core.connectors.sources.dropbox_sign import DropboxSignSource
from backend.core.connectors.sources.errors import ConnectorErrorKind
from backend.core.connectors.sources.google_calendar import (
    GoogleCalendarSource,
    stored_names,
)

pytestmark = pytest.mark.unit

DS_BASE = "https://demo.docusign.net/restapi/v2.1/accounts/11111111-2222-3333-4444-555555555555"
DS_CREDENTIALS = {
    "access_token": "ds-token",
    "base_uri": "https://demo.docusign.net",
    "account_id": "11111111-2222-3333-4444-555555555555",
}
ENV_A = "aaaaaaaa-0000-0000-0000-000000000001"
ENV_B = "aaaaaaaa-0000-0000-0000-000000000002"
SIGN_API = "https://api.hellosign.com/v3"
CAL_API = "https://www.googleapis.com/calendar/v3"
SIGN_ID = "b" * 40


def connector(connector_type):
    return SimpleNamespace(
        id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        connector_type=connector_type,
    )


def grant(monkeypatch, module, credentials, config=None):
    monkeypatch.setattr(
        f"{module}.open_connection",
        lambda *_a, **_k: ConnectionGrant(credentials=credentials, config=config or {}),
    )


async def drain(stream, state=None):
    return [record.data async for record in stream.read_records(SyncMode.INCREMENTAL, state)]


@pytest.fixture
def documents(monkeypatch):
    stored: dict[str, str] = {}
    saved: list[tuple[str, bytes]] = []

    def store(_factory, _connector, *, provider, record_id, title, data):
        saved.append((record_id, data))
        return f"file-{record_id}"

    monkeypatch.setattr(
        "backend.core.connectors.sources.esignature.stored_documents",
        lambda _f, _c, ids: {i: stored[i] for i in ids if i in stored},
    )
    monkeypatch.setattr("backend.core.connectors.sources.esignature.store_signed_pdf", store)
    return stored, saved


def docusign_source(monkeypatch, config=None):
    grant(monkeypatch, "backend.core.connectors.providers.docusign.client", DS_CREDENTIALS)
    source = DocuSignSource({"__lodge_background": True}, config or {})
    source.bind_runtime(session_factory=Mock(), connector=connector("docusign"))
    return source


# -- DocuSign reads -----------------------------------------------------------


@pytest.mark.asyncio
@respx.mock
async def test_docusign_pages_status_changes_and_keeps_documents_once(monkeypatch, documents):
    stored, saved = documents
    stored[ENV_B] = "file-existing"
    source = docusign_source(monkeypatch)
    page_one = {
        "envelopes": [
            {
                "envelopeId": ENV_A,
                "status": "completed",
                "emailSubject": "Agreement",
                "recipients": {"signers": [{"recipientId": "1", "email": "a@example.com"}]},
            }
        ],
        "endPosition": "0",
        "totalSetSize": "2",
    }
    page_two = {
        "envelopes": [{"envelopeId": ENV_B, "status": "completed"}],
        "endPosition": "1",
        "totalSetSize": "2",
    }
    listing = respx.get(f"{DS_BASE}/envelopes").mock(
        side_effect=[httpx.Response(200, json=page_one), httpx.Response(200, json=page_two)]
    )
    respx.get(f"{DS_BASE}/envelopes/{ENV_A}/documents/combined").mock(
        return_value=httpx.Response(200, content=b"%PDF-1.7 signed")
    )
    stream = source.streams()[0]
    rows = await drain(stream, {"from_date": "2026-10-01T00:00:00Z"})
    assert [row["envelopeId"] for row in rows] == [ENV_A, ENV_B]
    assert rows[0]["signed_document_file_id"] == f"file-{ENV_A}"
    assert rows[1]["signed_document_file_id"] == "file-existing"
    assert saved == [(ENV_A, b"%PDF-1.7 signed")]
    assert json.loads(rows[0]["recipients"])["signers"][0]["recipientId"] == "1"
    assert source.rows["recipients"][0]["recipientGroup"] == "signers"
    assert listing.calls[0].request.url.params["from_date"] == "2026-10-01T00:00:00Z"
    assert listing.calls[1].request.url.params["start_position"] == "1"
    state = stream.get_updated_state({"from_date": "2026-10-01T00:00:00Z"}, rows[-1])
    assert state["from_date"] > "2026-10-01T00:00:00Z"


@pytest.mark.asyncio
@respx.mock
async def test_docusign_first_sync_starts_at_configured_date(monkeypatch, documents):
    source = docusign_source(monkeypatch, {"start_date": "2024-01-31", "download_documents": False})
    listing = respx.get(f"{DS_BASE}/envelopes").mock(
        return_value=httpx.Response(200, json={"resultSetSize": "0"})
    )
    assert await drain(source.streams()[0]) == []
    assert listing.calls[0].request.url.params["from_date"] == "2024-01-31T00:00:00Z"


def test_docusign_rejects_bad_settings():
    with pytest.raises(ValueError):
        DocuSignSource({}, {"start_date": "yesterday"})
    with pytest.raises(ValueError):
        DocuSignSource({}, {"webhook_enabled": "yes"})


@pytest.mark.asyncio
@respx.mock
async def test_docusign_cancellation_stops_before_next_page(monkeypatch, documents):
    source = docusign_source(monkeypatch)
    source.set_cancel_checker(lambda: True)
    route = respx.get(f"{DS_BASE}/envelopes")
    with pytest.raises(DocuSignError, match="cancelled"):
        await drain(source.streams()[0])
    assert not route.called


@respx.mock
def test_docusign_rate_limit_is_classified_with_wait(monkeypatch):
    source = docusign_source(monkeypatch)
    respx.get(f"{DS_BASE}/envelopes").mock(
        return_value=httpx.Response(
            429,
            json={"errorCode": "HOURLY_APIINVOCATION_LIMIT_EXCEEDED"},
            headers={"X-RateLimit-Reset": str(int(datetime.now(timezone.utc).timestamp()) + 120)},
        )
    )
    with pytest.raises(DocuSignError) as raised:
        source.client.status_changes("2026-01-01T00:00:00Z", 0)
    error = source.categorize_error(raised.value)
    assert error.kind == ConnectorErrorKind.RATE_LIMITED
    assert 0 < error.retry_after <= 120


# -- DocuSign Connect ---------------------------------------------------------

CONNECT_EVENT = {
    "event": "envelope-completed",
    "retryCount": 0,
    "generatedDateTime": "2026-10-19T10:00:00Z",
    "data": {"envelopeId": ENV_A, "accountId": "x"},
}


def connect_signature(body: bytes, key: str) -> str:
    return base64.b64encode(hmac.new(key.encode(), body, hashlib.sha256).digest()).decode()


def test_connect_accepts_any_signature_from_any_key():
    body = json.dumps(CONNECT_EVENT).encode()
    headers = {
        "x-docusign-signature-1": "bogus",
        "x-docusign-signature-2": connect_signature(body, "key-two"),
    }
    payload = connect.verify_connect(body, headers, connect.hmac_keys("key-one key-two"))
    assert connect.event_envelope_id(payload) == ENV_A


@pytest.mark.parametrize(
    ("headers", "keys"),
    [
        ({}, ["key"]),
        ({"x-docusign-signature-1": "wrong"}, ["key"]),
        ({"x-docusign-signature-1": "anything"}, []),
    ],
)
def test_connect_rejects_unsigned_or_unconfigured(headers, keys):
    with pytest.raises(ValueError):
        connect.verify_connect(json.dumps(CONNECT_EVENT).encode(), headers, keys)


def test_connect_rejects_tampered_body():
    body = json.dumps(CONNECT_EVENT).encode()
    signature = connect_signature(body, "key")
    tampered = body.replace(b"completed", b"voided")
    with pytest.raises(ValueError):
        connect.verify_connect(tampered, {"x-docusign-signature-1": signature}, ["key"])


def test_connect_redelivery_has_the_same_identity():
    assert connect.event_identity(CONNECT_EVENT) == connect.event_identity(
        {**CONNECT_EVENT, "retryCount": 3}
    )
    assert connect.event_identity(CONNECT_EVENT) != connect.event_identity(
        {**CONNECT_EVENT, "event": "envelope-voided"}
    )


@pytest.mark.asyncio
@respx.mock
async def test_connect_dispatch_rereads_named_envelope_and_acknowledges(monkeypatch, documents):
    source = docusign_source(monkeypatch, {"webhook_enabled": True})
    event = SimpleNamespace(
        event_id="e" * 64,
        raw_body=json.dumps(CONNECT_EVENT),
        received_at=datetime(2026, 10, 19, tzinfo=timezone.utc),
    )
    monkeypatch.setattr(
        "backend.core.connectors.sources.esignature.inbox_events", lambda *_a: [event]
    )
    respx.get(f"{DS_BASE}/envelopes/{ENV_A}").mock(
        return_value=httpx.Response(200, json={"envelopeId": ENV_A, "status": "completed"})
    )
    respx.get(f"{DS_BASE}/envelopes/{ENV_A}/documents/combined").mock(
        return_value=httpx.Response(200, content=b"%PDF signed")
    )
    source.set_runtime_context({"webhook_event_ids": ["e" * 64]})
    rows = await drain(source.streams()[0])
    assert rows[0]["envelopeId"] == ENV_A
    assert source.rows["envelopes"][0]["status"] == "completed"
    committed, acknowledged = [], []
    monkeypatch.setattr(
        "backend.core.connectors.sources.esignature.commit_tabular_table",
        lambda **kw: committed.append(kw["source_path"]) or {"id": "t"},
    )
    monkeypatch.setattr(
        "backend.core.connectors.sources.esignature.mark_processed",
        lambda _f, _c, ids: acknowledged.extend(ids),
    )
    source.finalize_sync(
        session_factory=Mock(), connector=source._connector, processed_document_ids=[]
    )
    assert committed == ["docusign:envelopes", "docusign:events"]
    assert acknowledged == ["e" * 64]


def test_dispatch_is_refused_when_events_are_disabled(monkeypatch):
    source = docusign_source(monkeypatch)
    with pytest.raises(DocuSignError, match="disabled"):
        source.set_runtime_context({"webhook_event_ids": ["e" * 64]})


# -- Dropbox Sign -------------------------------------------------------------


def sign_event(api_key="key-1", event_type="signature_request_all_signed"):
    event_time = "1760870000"
    return {
        "event": {
            "event_time": event_time,
            "event_type": event_type,
            "event_hash": hmac.new(
                api_key.encode(), f"{event_time}{event_type}".encode(), hashlib.sha256
            ).hexdigest(),
        },
        "signature_request": {"signature_request_id": SIGN_ID},
    }


def multipart(text: str) -> tuple[bytes, dict[str, str]]:
    boundary = "lodgeboundary"
    disposition = 'Content-Disposition: form-data; name="json"'
    body = f"--{boundary}\r\n{disposition}\r\n\r\n{text}\r\n--{boundary}--\r\n".encode()
    return body, {"content-type": f"multipart/form-data; boundary={boundary}"}


def test_dropbox_sign_callback_accepted_from_multipart():
    text = json.dumps(sign_event())
    body, headers = multipart(text)
    payload, stored = callbacks.verify_callback(body, headers, "key-1")
    assert stored == text
    assert callbacks.event_signature_request_id(payload) == SIGN_ID


def test_dropbox_sign_callback_accepted_from_form_encoding():
    from urllib.parse import urlencode

    body = urlencode({"json": json.dumps(sign_event())}).encode()
    payload, _ = callbacks.verify_callback(
        body, {"Content-Type": "application/x-www-form-urlencoded"}, "key-1"
    )
    assert payload["event"]["event_type"] == "signature_request_all_signed"


@pytest.mark.parametrize(
    ("event", "key"),
    [
        (sign_event(api_key="other"), "key-1"),
        ({**sign_event(), "event": {**sign_event()["event"], "event_type": "x"}}, "key-1"),
        (sign_event(), ""),
        ({"signature_request": {}}, "key-1"),
    ],
)
def test_dropbox_sign_callback_rejects_bad_hash(event, key):
    body, headers = multipart(json.dumps(event))
    with pytest.raises(ValueError):
        callbacks.verify_callback(body, headers, key)


def test_dropbox_sign_events_in_same_second_are_distinct():
    one = sign_event()
    two = {**one, "signature_request": {"signature_request_id": "c" * 40}}
    assert callbacks.event_identity(one) != callbacks.event_identity(two)


@pytest.mark.asyncio
@respx.mock
async def test_dropbox_sign_reads_every_page(monkeypatch, documents):
    _, saved = documents
    grant(monkeypatch, "backend.core.connectors.providers.dropbox_sign.client", {"api_key": "k"})
    source = DropboxSignSource({}, {"include_team_requests": True})
    source.bind_runtime(session_factory=Mock(), connector=connector("dropbox_sign"))
    first = {
        "signature_requests": [
            {
                "signature_request_id": SIGN_ID,
                "is_complete": True,
                "title": "Agreement",
                "signatures": [{"signature_id": "s1", "status_code": "signed"}],
            }
        ],
        "list_info": {"page": 1, "num_pages": 2},
    }
    second = {
        "signature_requests": [{"signature_request_id": "c" * 40, "is_complete": False}],
        "list_info": {"page": 2, "num_pages": 2},
    }
    listing = respx.get(f"{SIGN_API}/signature_request/list").mock(
        side_effect=[httpx.Response(200, json=first), httpx.Response(200, json=second)]
    )
    respx.get(f"{SIGN_API}/signature_request/files/{SIGN_ID}").mock(
        return_value=httpx.Response(200, content=b"%PDF signed")
    )
    rows = await drain(source.streams()[0])
    assert [row["signature_request_id"] for row in rows] == [SIGN_ID, "c" * 40]
    assert listing.calls[0].request.url.params["account_id"] == "all"
    assert listing.calls[1].request.url.params["page"] == "2"
    assert saved == [(SIGN_ID, b"%PDF signed")]
    assert source.rows["signatures"] == [
        {"signature_id": "s1", "status_code": "signed", "signature_request_id": SIGN_ID}
    ]


# -- Google Calendar ----------------------------------------------------------


def calendar_source(monkeypatch, config=None):
    grant(
        monkeypatch,
        "backend.core.connectors.providers.google_calendar.client",
        {"access_token": "g"},
    )
    source = GoogleCalendarSource({}, config or {})
    source.bind_runtime(session_factory=Mock(), connector=connector("google_calendar"))
    return source


def calendar_list(*ids):
    return httpx.Response(200, json={"items": [{"id": value, "summary": value} for value in ids]})


@pytest.mark.asyncio
@respx.mock
async def test_calendar_first_sync_pages_and_keeps_token(monkeypatch):
    source = calendar_source(monkeypatch)
    respx.get(f"{CAL_API}/users/me/calendarList").mock(return_value=calendar_list("games"))
    events = respx.get(f"{CAL_API}/calendars/games/events").mock(
        side_effect=[
            httpx.Response(
                200, json={"items": [{"id": "e1", "status": "confirmed"}], "nextPageToken": "p2"}
            ),
            httpx.Response(
                200,
                json={
                    "items": [{"id": "e2", "start": {"date": "2026-11-14"}}],
                    "nextSyncToken": "s1",
                },
            ),
        ]
    )
    stream = source.streams()[0]
    rows = await drain(stream, {})
    assert [row["id"] for row in rows] == ["e1", "e2"]
    assert json.loads(rows[1]["start"]) == {"date": "2026-11-14"}
    assert "syncToken" not in events.calls[0].request.url.params
    assert events.calls[0].request.url.params["showDeleted"] == "true"
    assert events.calls[1].request.url.params["pageToken"] == "p2"
    assert stream.get_updated_state({}, rows[-1]) == {"sync_tokens": {"games": "s1"}}


@pytest.mark.asyncio
@respx.mock
async def test_calendar_incremental_sync_sends_token(monkeypatch):
    source = calendar_source(monkeypatch, {"calendar_ids": ["games"]})
    respx.get(f"{CAL_API}/users/me/calendarList").mock(return_value=calendar_list("games", "other"))
    events = respx.get(f"{CAL_API}/calendars/games/events").mock(
        return_value=httpx.Response(
            200, json={"items": [{"id": "e1", "status": "cancelled"}], "nextSyncToken": "s2"}
        )
    )
    stream = source.streams()[0]
    rows = await drain(stream, {"sync_tokens": {"games": "s1", "old": "x"}})
    assert rows == [{"id": "e1", "status": "cancelled", "calendar_id": "games"}]
    assert events.calls[0].request.url.params["syncToken"] == "s1"
    assert stream.get_updated_state({"sync_tokens": {"games": "s1", "old": "x"}}, rows[0]) == {
        "sync_tokens": {"games": "s2", "old": "x"}
    }
    assert [row["id"] for row in source.calendars] == ["games"]


@pytest.mark.asyncio
@respx.mock
async def test_calendar_expired_token_resyncs_and_cancels_missing(monkeypatch):
    source = calendar_source(monkeypatch)
    respx.get(f"{CAL_API}/users/me/calendarList").mock(return_value=calendar_list("games"))
    events = respx.get(f"{CAL_API}/calendars/games/events").mock(
        side_effect=[
            httpx.Response(
                410, json={"error": {"code": 410, "errors": [{"reason": "fullSyncRequired"}]}}
            ),
            httpx.Response(
                200, json={"items": [{"id": "e1", "status": "confirmed"}], "nextSyncToken": "s9"}
            ),
        ]
    )
    seen_sets = []

    def missing(_factory, _connector, calendar_id, seen):
        seen_sets.append((calendar_id, seen))
        return [{"calendar_id": "games", "id": "gone", "summary": "Old", "status": "cancelled"}]

    monkeypatch.setattr(
        "backend.core.connectors.sources.google_calendar.active_rows_missing", missing
    )
    stream = source.streams()[0]
    rows = await drain(stream, {"sync_tokens": {"games": "stale"}})
    assert [row["id"] for row in rows] == ["e1", "gone"]
    assert seen_sets == [("games", {"e1"})]
    assert "syncToken" not in events.calls[1].request.url.params
    assert stream.get_updated_state({"sync_tokens": {"games": "stale"}}, rows[-1]) == {
        "sync_tokens": {"games": "s9"}
    }
    assert [row["id"] for row in source.events] == ["e1", "gone"]


@pytest.mark.asyncio
@respx.mock
async def test_calendar_missing_selected_calendar_fails_loudly(monkeypatch):
    source = calendar_source(monkeypatch, {"calendar_ids": ["removed"]})
    respx.get(f"{CAL_API}/users/me/calendarList").mock(return_value=calendar_list("games"))
    with pytest.raises(GoogleCalendarError, match="removed"):
        await drain(source.streams()[0])


@pytest.mark.asyncio
async def test_calendar_cancellation_stops_before_listing(monkeypatch):
    source = calendar_source(monkeypatch)
    source.set_cancel_checker(lambda: True)
    with respx.mock(assert_all_called=False) as mock:
        route = mock.route()
        with pytest.raises(GoogleCalendarError, match="cancelled"):
            await drain(source.streams()[0])
        assert not route.called


@respx.mock
@pytest.mark.parametrize(
    ("status", "body", "kind"),
    [
        (
            403,
            {"error": {"errors": [{"reason": "userRateLimitExceeded"}]}},
            ConnectorErrorKind.RATE_LIMITED,
        ),
        (
            429,
            {"error": {"errors": [{"reason": "rateLimitExceeded"}]}},
            ConnectorErrorKind.RATE_LIMITED,
        ),
        (
            403,
            {"error": {"errors": [{"reason": "forbidden"}]}},
            ConnectorErrorKind.PERMISSION_DRIFT,
        ),
        (401, {"error": {"message": "Invalid Credentials"}}, ConnectorErrorKind.AUTH_REVOKED),
        (503, {"error": {"message": "Backend Error"}}, ConnectorErrorKind.UPSTREAM_5XX),
    ],
)
def test_calendar_error_classification(monkeypatch, status, body, kind):
    source = calendar_source(monkeypatch)
    respx.get(f"{CAL_API}/users/me/calendarList/primary").mock(
        return_value=httpx.Response(status, json=body)
    )
    ok, message = source.check_connection()
    assert not ok and message
    with pytest.raises(GoogleCalendarError) as raised:
        source.client.primary_calendar_id()
    assert source.categorize_error(raised.value).kind == kind


def test_rows_land_in_stored_column_names():
    assert stored_names({"htmlLink": "x", "calendar_id": "c", "id": "1"}) == {
        "htmllink": "x",
        "calendar_id": "c",
        "id": "1",
    }
