"""Unit tests for the Gmail messages table and full-mailbox paging."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest
import requests
import responses

from backend.core.connectors.sources.base import SyncMode
from backend.core.connectors.sources.gmail import GmailSource
from backend.core.connectors.sources.gmail import messages as gmail_messages
from backend.core.connectors.sources.gmail.messages import (
    GMAIL_MESSAGES_DISPLAY_NAME,
    GMAIL_MESSAGES_SOURCE_PATH,
    message_rows,
)
from backend.core.connectors.sources.http_json import HttpJsonSource
from backend.tests.unit.operations._gmail_connector_test_helpers import (
    DEFAULT_CREDS,
    GMAIL_BASE,
    _body_data,
    gmail_http_error,
    gmail_label,
    gmail_thread,
)
from backend.tests.unit.misc._http_json_test_helpers import drain_stream

pytestmark = pytest.mark.unit

_COLUMNS = [
    "message_id",
    "thread_id",
    "internal_date",
    "from_email",
    "from_name",
    "to_emails",
    "cc_emails",
    "subject",
    "label_ids",
    "is_sent",
    "snippet",
    "permalink",
]


def _message(
    message_id: str,
    *,
    thread_id: str = "thread-1",
    headers: list[tuple[str, str]] | None = None,
    labels: list[str] | None = None,
    snippet: str = "Short preview",
    body: str = "Full body text",
    internal_date: str = "1778594400000",
) -> dict[str, Any]:
    return {
        "id": message_id,
        "threadId": thread_id,
        "labelIds": labels if labels is not None else ["INBOX"],
        "snippet": snippet,
        "internalDate": internal_date,
        "payload": {
            "mimeType": "text/plain",
            "headers": [
                {"name": name, "value": value}
                for name, value in (
                    headers
                    if headers is not None
                    else [("From", "alice@example.com"), ("To", "team@example.com")]
                )
            ],
            "body": {"data": _body_data(body)},
        },
    }


def test_message_row_parses_headers_into_lowercase_address_lists() -> None:
    message = _message(
        "msg-1",
        headers=[
            ("From", '"Smith, Alice" <Alice.Smith@Example.COM>'),
            ("To", "Bob <BOB@corp.example>, carol@Corp.Example"),
            ("To", "dave@corp.example, bob@corp.example"),
            ("Cc", '"Doe, Jane" <JANE@z.example>, undisclosed-recipients:;'),
            ("Subject", "  Quarterly numbers  "),
        ],
        labels=["INBOX", "IMPORTANT"],
        snippet="Numbers attached &amp; ready &#39;now&#39;",
    )

    [row] = message_rows({"id": "thread-1", "messages": [message]})

    assert list(row) == _COLUMNS
    assert row == {
        "message_id": "msg-1",
        "thread_id": "thread-1",
        "internal_date": "2026-05-12T14:00:00+00:00",
        "from_email": "alice.smith@example.com",
        "from_name": "Smith, Alice",
        "to_emails": json.dumps(["bob@corp.example", "carol@corp.example", "dave@corp.example"]),
        "cc_emails": json.dumps(["jane@z.example"]),
        "subject": "Quarterly numbers",
        "label_ids": json.dumps(["INBOX", "IMPORTANT"]),
        "is_sent": False,
        "snippet": "Numbers attached & ready 'now'",
        "permalink": "https://mail.google.com/mail/u/0/#all/thread-1",
    }


def test_message_row_marks_missing_headers_as_null() -> None:
    message = _message("msg-1", headers=[], snippet="", internal_date="not-a-number")
    [row] = message_rows({"id": "thread-1", "messages": [message]})
    assert row["from_email"] is None
    assert row["from_name"] is None
    assert row["subject"] is None
    assert row["snippet"] is None
    assert row["internal_date"] is None
    assert row["to_emails"] == "[]"
    assert row["cc_emails"] == "[]"


@pytest.mark.parametrize("value", ["99999999999999999999999", "-99999999999999999999", None, True])
def test_unusable_internal_date_is_null(value: Any) -> None:
    message = _message("msg-1")
    message["internalDate"] = value
    [row] = message_rows({"id": "thread-1", "messages": [message]})
    assert row["internal_date"] is None


def test_message_row_rejects_a_message_without_an_id() -> None:
    message = _message("msg-1")
    del message["id"]
    with pytest.raises(ValueError, match="without an ID"):
        message_rows({"id": "thread-1", "messages": [message]})


@pytest.mark.parametrize(
    ("labels", "expected"),
    [
        (["SENT"], True),
        (["SENT", "INBOX", "IMPORTANT"], True),
        (["INBOX"], False),
        (["DRAFT"], False),
        ([], False),
    ],
)
def test_is_sent_follows_the_sent_label(labels: list[str], expected: bool) -> None:
    [row] = message_rows({"id": "thread-1", "messages": [_message("msg-1", labels=labels)]})
    assert row["is_sent"] is expected


def test_message_rows_never_carry_bodies() -> None:
    plain_secret = "PLAIN-BODY-ONLY-7f3a"
    html_secret = "HTML-BODY-ONLY-91bc"
    multipart = _message("msg-2", snippet="Preview text")
    multipart["payload"] = {
        "mimeType": "multipart/alternative",
        "headers": [{"name": "From", "value": "alice@example.com"}],
        "parts": [
            {"mimeType": "text/plain", "body": {"data": _body_data(f"Hello {plain_secret}")}},
            {
                "mimeType": "text/html",
                "body": {"data": _body_data(f"<p>Hello {html_secret}</p>")},
            },
        ],
    }
    thread = {
        "id": "thread-1",
        "messages": [_message("msg-1", body=f"Body {plain_secret}"), multipart],
    }

    rows = message_rows(thread)

    encoded = json.dumps(rows)
    assert plain_secret not in encoded
    assert html_secret not in encoded
    assert _body_data(plain_secret) not in encoded
    assert [row["snippet"] for row in rows] == ["Short preview", "Preview text"]


def test_config_reads_every_thread_by_default_and_honors_an_explicit_limit() -> None:
    assert GmailSource(credentials=DEFAULT_CREDS, config={})._max_threads is None
    assert GmailSource(credentials=DEFAULT_CREDS, config={"max_threads": ""})._max_threads is None
    explicit = GmailSource(credentials=DEFAULT_CREDS, config={"max_threads": 20_000})
    assert explicit._max_threads == 20_000
    assert explicit._threads_stream_spec().max_records == 20_000
    with pytest.raises(ValueError, match="at least 1"):
        GmailSource(credentials=DEFAULT_CREDS, config={"max_threads": 0})


def test_source_declares_the_messages_table() -> None:
    assert GmailSource.OUTPUT_KINDS == ("documents", "tables")
    assert GmailSource.predict_table_names({}) == [GMAIL_MESSAGES_DISPLAY_NAME]


class _FakeGmail:
    """Serves threads.list pages and threads.get details without HTTP."""

    def __init__(self, *, thread_count: int, page_size: int = 100) -> None:
        self.thread_ids = [f"t{index:05d}" for index in range(thread_count)]
        self.page_size = page_size
        self.list_calls: list[str | None] = []
        self.detail_calls = 0

    def fetch(self, spec: Any, *, cursor: str | None) -> dict[str, Any]:
        assert spec.method == "GET"
        if spec.name == "threads":
            self.list_calls.append(cursor)
            start = int(cursor or 0)
            page = self.thread_ids[start : start + self.page_size]
            payload: dict[str, Any] = {"threads": [gmail_thread(tid, "s") for tid in page]}
            if start + self.page_size < len(self.thread_ids):
                payload["nextPageToken"] = str(start + self.page_size)
            return payload
        assert spec.name == "thread_detail"
        self.detail_calls += 1
        thread_id = spec.url.rsplit("/", 1)[1]
        return {
            "id": thread_id,
            "historyId": "1",
            "messages": [
                _message(f"{thread_id}-m", thread_id=thread_id, body=f"secret body {thread_id}")
            ],
        }


def _capture_commits(monkeypatch: pytest.MonkeyPatch) -> list[list[dict[str, Any]]]:
    batches: list[list[dict[str, Any]]] = []

    def fake_commit(**kwargs: Any) -> dict[str, Any]:
        assert kwargs["display_name"] == GMAIL_MESSAGES_DISPLAY_NAME
        assert kwargs["source_path"] == GMAIL_MESSAGES_SOURCE_PATH
        assert kwargs["key_columns"] == ["message_id"]
        assert "write_mode" not in kwargs  # upsert by message_id
        batches.append(list(kwargs["rows"]))
        return {
            "id": "table-1",
            "rows": len(kwargs["rows"]),
            "mode": "snapshot" if len(batches) == 1 else "upsert",
            "display_name": kwargs["display_name"],
        }

    monkeypatch.setattr(gmail_messages, "commit_tabular_table", fake_commit)
    return batches


def test_sync_pages_past_five_thousand_threads_and_streams_table_batches(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _FakeGmail(thread_count=5_150)
    batches = _capture_commits(monkeypatch)
    source = GmailSource(credentials=DEFAULT_CREDS, config={})
    monkeypatch.setattr(source, "_fetch_page", fake.fetch)
    connector = object()
    source.messages.bind(session_factory=lambda: None, connector=connector)
    [stream] = source.streams()

    records = asyncio.run(drain_stream(stream, SyncMode.INCREMENTAL))
    result = source.finalize_sync(
        session_factory=lambda: None, connector=connector, processed_document_ids=[]
    )

    assert [record.data["id"] for record in records] == fake.thread_ids
    assert len(fake.list_calls) == 52
    assert fake.detail_calls == 5_150
    assert [len(batch) for batch in batches] == [5_000, 150]
    message_ids = [row["message_id"] for batch in batches for row in batch]
    assert len(message_ids) == len(set(message_ids)) == 5_150
    assert all("secret body" not in json.dumps(batch) for batch in batches)
    assert result == {
        "gmail": {
            "tables": [
                {
                    "id": "table-1",
                    "rows": 5_150,
                    "mode": "upsert",
                    "display_name": GMAIL_MESSAGES_DISPLAY_NAME,
                    "batches": 2,
                }
            ]
        }
    }


def test_explicit_thread_limit_stops_listing(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = _FakeGmail(thread_count=500, page_size=100)
    _capture_commits(monkeypatch)
    source = GmailSource(credentials=DEFAULT_CREDS, config={"max_threads": 150})
    monkeypatch.setattr(source, "_fetch_page", fake.fetch)
    [stream] = source.streams()

    records = asyncio.run(drain_stream(stream, SyncMode.INCREMENTAL))

    assert len(records) == 150
    assert len(fake.list_calls) == 2
    assert fake.detail_calls == 150


def test_listing_waits_out_the_per_user_quota(monkeypatch: pytest.MonkeyPatch) -> None:
    source = GmailSource(credentials=DEFAULT_CREDS, config={})
    _capture_commits(monkeypatch)
    sleeps: list[float] = []
    monkeypatch.setattr("backend.core.connectors.sources.gmail.time.sleep", sleeps.append)
    fake = _FakeGmail(thread_count=1)
    calls = {"list": 0}

    def throttled(self: Any, spec: Any, *, cursor: str | None) -> dict[str, Any]:
        if spec.name == "threads":
            calls["list"] += 1
            if calls["list"] == 1:
                raise gmail_http_error(429, {"error": {"code": 429}})
        return fake.fetch(spec, cursor=cursor)

    monkeypatch.setattr(HttpJsonSource, "_fetch_page", throttled)
    [stream] = source.streams()
    records = asyncio.run(drain_stream(stream, SyncMode.INCREMENTAL))

    assert [record.data["id"] for record in records] == ["t00000"]
    assert sleeps == [2]


def test_mid_stream_flush_requires_a_bound_runtime(monkeypatch: pytest.MonkeyPatch) -> None:
    _capture_commits(monkeypatch)
    monkeypatch.setattr(gmail_messages, "_FLUSH_ROWS", 1)
    source = GmailSource(credentials=DEFAULT_CREDS, config={})
    monkeypatch.setattr(source, "_fetch_page", _FakeGmail(thread_count=1).fetch)
    [stream] = source.streams()
    with pytest.raises(RuntimeError, match="runtime must be bound"):
        asyncio.run(drain_stream(stream, SyncMode.INCREMENTAL))


def test_finalize_without_messages_reports_no_tables() -> None:
    source = GmailSource(credentials=DEFAULT_CREDS, config={})
    result = source.finalize_sync(
        session_factory=lambda: None, connector=object(), processed_document_ids=[]
    )
    assert result == {"gmail": {"tables": []}}


@responses.activate
def test_preview_reads_every_thread_without_a_limit() -> None:
    responses.add(
        responses.GET,
        f"{GMAIL_BASE}/labels",
        json={"labels": [gmail_label("INBOX", "INBOX", label_type="system")]},
    )
    responses.add(
        responses.GET,
        f"{GMAIL_BASE}/threads",
        json={"threads": [gmail_thread("thread-1", "one")], "resultSizeEstimate": 12_000},
    )
    source = GmailSource(credentials=DEFAULT_CREDS, config={})
    preview = asyncio.run(
        source.preview_sync(session_factory=lambda: None, connector=None, streams=[])
    )
    assert preview["totals"]["records_found"] == 12_000
    assert preview["totals"]["records_to_process"] == 12_000
    assert preview["totals"]["records_to_skip"] == 0
    assert preview["warnings"] == []
    assert preview["query"]["max_threads"] is None
    assert responses.calls[1].request.params["maxResults"] == "10"


@responses.activate
def test_preview_warns_when_the_thread_limit_leaves_threads_out() -> None:
    responses.add(responses.GET, f"{GMAIL_BASE}/labels", json={"labels": []})
    responses.add(
        responses.GET,
        f"{GMAIL_BASE}/threads",
        json={"threads": [], "resultSizeEstimate": 9_000},
    )
    source = GmailSource(credentials=DEFAULT_CREDS, config={"max_threads": 6_000})
    preview = asyncio.run(
        source.preview_sync(session_factory=lambda: None, connector=None, streams=[])
    )
    assert preview["totals"]["records_to_process"] == 6_000
    assert preview["totals"]["records_to_skip"] == 3_000
    assert preview["warnings"] == [
        "Gmail estimates 9,000 matching threads; the Thread limit setting reads only the "
        "first 6,000 per sync. Clear Thread limit to read every matching thread."
    ]


def test_rate_limit_helper_still_surfaces_non_quota_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = GmailSource(credentials=DEFAULT_CREDS, config={})

    def denied(self: Any, spec: Any, *, cursor: str | None) -> dict[str, Any]:
        raise gmail_http_error(401, {"error": {"code": 401}})

    monkeypatch.setattr(HttpJsonSource, "_fetch_page", denied)
    with pytest.raises(requests.HTTPError):
        source.fetch_thread("thread-1")
