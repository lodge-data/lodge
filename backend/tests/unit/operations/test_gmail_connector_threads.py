"""Unit tests for Gmail thread stream reads."""

from __future__ import annotations

import asyncio

import pytest
import responses
from responses import matchers

from backend.core.connectors.sources.base import SyncMode
from backend.core.connectors.sources.gmail import GmailSource
from backend.tests.unit.operations._gmail_connector_test_helpers import (
    DEFAULT_CONFIG,
    DEFAULT_CREDS,
    GMAIL_BASE,
    add_gmail_thread_detail,
    gmail_label,
    gmail_message,
    gmail_multipart_message,
    gmail_thread,
)
from backend.tests.unit.misc._http_json_test_helpers import drain_stream

pytestmark = pytest.mark.unit


@responses.activate
def test_threads_stream_paginates_via_page_token() -> None:
    """Gmail's threads.list uses nextPageToken in the response and pageToken in the request."""
    responses.add(
        responses.GET,
        f"{GMAIL_BASE}/threads",
        match=[matchers.query_param_matcher({"maxResults": "100"})],
        json={
            "threads": [
                gmail_thread("thread-1", "Welcome to your inbox"),
                gmail_thread("thread-2", "RFC 9420: Messaging Layer Security"),
            ],
            "nextPageToken": "page-2-token",
            "resultSizeEstimate": 5,
        },
        status=200,
    )
    responses.add(
        responses.GET,
        f"{GMAIL_BASE}/threads",
        match=[matchers.query_param_matcher({"maxResults": "100", "pageToken": "page-2-token"})],
        json={
            "threads": [
                gmail_thread("thread-3", "Quarterly research review"),
            ],
            "resultSizeEstimate": 3,
        },
        status=200,
    )
    add_gmail_thread_detail("thread-1")
    add_gmail_thread_detail("thread-2")
    add_gmail_thread_detail("thread-3")

    source = GmailSource(credentials=DEFAULT_CREDS, config=DEFAULT_CONFIG)
    threads_stream = next(s for s in source.streams() if s.name == "threads")
    records = asyncio.run(drain_stream(threads_stream, SyncMode.FULL_REFRESH))
    ids = [r.data["id"] for r in records]
    assert ids == ["thread-1", "thread-2", "thread-3"]


@responses.activate
def test_threads_stream_applies_gmail_settings_to_query_params() -> None:
    responses.add(
        responses.GET,
        f"{GMAIL_BASE}/labels",
        json={"labels": [gmail_label("INBOX", "INBOX", "system"), gmail_label("Label_1", "Work")]},
        status=200,
    )
    responses.add(
        responses.GET,
        f"{GMAIL_BASE}/threads",
        match=[
            matchers.query_param_matcher(
                {
                    "maxResults": "25",
                    "q": "newer_than:30d from:alice@example.com",
                    "labelIds": ["INBOX", "Label_1"],
                    "includeSpamTrash": "true",
                }
            )
        ],
        json={"threads": [gmail_thread("thread-1", "Filtered result")]},
        status=200,
    )
    add_gmail_thread_detail("thread-1", subject="Filtered result", body="Filtered readable body")

    source = GmailSource(
        credentials=DEFAULT_CREDS,
        config={
            "query": " newer_than:30d from:alice@example.com ",
            "label_ids": ["INBOX", "Label_1"],
            "include_spam_trash": True,
            "max_threads": 25,
        },
    )
    threads_stream = next(s for s in source.streams() if s.name == "threads")
    records = asyncio.run(drain_stream(threads_stream, SyncMode.FULL_REFRESH))
    assert [r.data["id"] for r in records] == ["thread-1"]


@responses.activate
def test_threads_stream_honors_max_threads_limit() -> None:
    responses.add(
        responses.GET,
        f"{GMAIL_BASE}/threads",
        match=[matchers.query_param_matcher({"maxResults": "2"})],
        json={
            "threads": [
                gmail_thread("thread-1", "one"),
                gmail_thread("thread-2", "two"),
                gmail_thread("thread-3", "three"),
            ],
            "nextPageToken": "page-2-token",
            "resultSizeEstimate": 3,
        },
        status=200,
    )
    add_gmail_thread_detail("thread-1")
    add_gmail_thread_detail("thread-2")

    source = GmailSource(credentials=DEFAULT_CREDS, config={"max_threads": 2})
    threads_stream = next(s for s in source.streams() if s.name == "threads")
    records = asyncio.run(drain_stream(threads_stream, SyncMode.FULL_REFRESH))
    assert [r.data["id"] for r in records] == ["thread-1", "thread-2"]
    assert len(responses.calls) == 3


@responses.activate
def test_threads_stream_stops_on_null_next_page_token() -> None:
    responses.add(
        responses.GET,
        f"{GMAIL_BASE}/threads",
        json={
            "threads": [gmail_thread("only-thread", "")],
            "nextPageToken": None,
            "resultSizeEstimate": 1,
        },
        status=200,
    )
    add_gmail_thread_detail("only-thread")

    source = GmailSource(credentials=DEFAULT_CREDS, config=DEFAULT_CONFIG)
    threads_stream = next(s for s in source.streams() if s.name == "threads")
    records = asyncio.run(drain_stream(threads_stream, SyncMode.FULL_REFRESH))
    assert [r.data["id"] for r in records] == ["only-thread"]
    assert len(responses.calls) == 2


@responses.activate
def test_threads_stream_hydrates_readable_email_text() -> None:
    responses.add(
        responses.GET,
        f"{GMAIL_BASE}/threads",
        json={"threads": [gmail_thread("thread-1", "Grant update")], "resultSizeEstimate": 1},
        status=200,
    )
    add_gmail_thread_detail(
        "thread-1",
        subject="Grant update",
        body="The report is ready for review.\nPlease check the attached notes.",
    )

    source = GmailSource(credentials=DEFAULT_CREDS, config=DEFAULT_CONFIG)
    threads_stream = next(s for s in source.streams() if s.name == "threads")
    records = asyncio.run(drain_stream(threads_stream, SyncMode.FULL_REFRESH))
    assert len(records) == 1
    record = records[0].data
    assert record["_lodge_document_title"] == "Gmail: Grant update"
    assert "Subject: Grant update" in record["_lodge_document_text"]
    assert "From: alice@example.com" in record["_lodge_document_text"]
    assert "The report is ready for review." in record["_lodge_document_text"]
    assert record["message_count"] == 1


@responses.activate
def test_threads_stream_prefers_plain_text_over_html_alternative() -> None:
    responses.add(
        responses.GET,
        f"{GMAIL_BASE}/threads",
        json={"threads": [gmail_thread("thread-1", "Plain preferred")], "resultSizeEstimate": 1},
        status=200,
    )
    responses.add(
        responses.GET,
        f"{GMAIL_BASE}/threads/thread-1",
        match=[matchers.query_param_matcher({"format": "full"})],
        json={
            "id": "thread-1",
            "historyId": "12345",
            "snippet": "Plain preferred",
            "messages": [
                gmail_multipart_message(
                    "message-1",
                    subject="Plain preferred",
                    plain="Use this clean plain text body.",
                    html="<html><body><p>Do not use this HTML body.</p></body></html>",
                )
            ],
        },
        status=200,
    )

    source = GmailSource(credentials=DEFAULT_CREDS, config=DEFAULT_CONFIG)
    threads_stream = next(s for s in source.streams() if s.name == "threads")
    records = asyncio.run(drain_stream(threads_stream, SyncMode.FULL_REFRESH))
    text = records[0].data["_lodge_document_text"]
    assert "Use this clean plain text body." in text
    assert "Do not use this HTML body." not in text


@responses.activate
def test_threads_stream_extracts_html_when_plain_text_is_missing() -> None:
    responses.add(
        responses.GET,
        f"{GMAIL_BASE}/threads",
        json={"threads": [gmail_thread("thread-1", "HTML only")], "resultSizeEstimate": 1},
        status=200,
    )
    responses.add(
        responses.GET,
        f"{GMAIL_BASE}/threads/thread-1",
        match=[matchers.query_param_matcher({"format": "full"})],
        json={
            "id": "thread-1",
            "historyId": "12345",
            "snippet": "HTML only",
            "messages": [
                gmail_message(
                    "message-1",
                    subject="HTML only",
                    body="<html><body><h1>Hello</h1><p>Readable HTML body.</p></body></html>",
                    mime_type="text/html",
                )
            ],
        },
        status=200,
    )

    source = GmailSource(credentials=DEFAULT_CREDS, config=DEFAULT_CONFIG)
    threads_stream = next(s for s in source.streams() if s.name == "threads")
    records = asyncio.run(drain_stream(threads_stream, SyncMode.FULL_REFRESH))
    text = records[0].data["_lodge_document_text"]
    assert "Hello" in text
    assert "Readable HTML body." in text
    assert "<html>" not in text


@responses.activate
def test_threads_stream_falls_back_to_snippet_when_body_is_empty() -> None:
    responses.add(
        responses.GET,
        f"{GMAIL_BASE}/threads",
        json={"threads": [gmail_thread("thread-1", "Only snippet text")], "resultSizeEstimate": 1},
        status=200,
    )
    responses.add(
        responses.GET,
        f"{GMAIL_BASE}/threads/thread-1",
        match=[matchers.query_param_matcher({"format": "full"})],
        json={
            "id": "thread-1",
            "historyId": "12345",
            "snippet": "Only snippet text",
            "messages": [{"id": "message-1", "snippet": "Message snippet"}],
        },
        status=200,
    )

    source = GmailSource(credentials=DEFAULT_CREDS, config=DEFAULT_CONFIG)
    threads_stream = next(s for s in source.streams() if s.name == "threads")
    records = asyncio.run(drain_stream(threads_stream, SyncMode.FULL_REFRESH))
    text = records[0].data["_lodge_document_text"]
    assert "Thread snippet: Only snippet text" in text
    assert "Snippet: Message snippet" in text


@responses.activate
def test_threads_stream_falls_back_to_utf8_for_unknown_charset() -> None:
    responses.add(
        responses.GET,
        f"{GMAIL_BASE}/threads",
        json={"threads": [gmail_thread("thread-1", "Unknown charset")], "resultSizeEstimate": 1},
        status=200,
    )
    responses.add(
        responses.GET,
        f"{GMAIL_BASE}/threads/thread-1",
        match=[matchers.query_param_matcher({"format": "full"})],
        json={
            "id": "thread-1",
            "historyId": "12345",
            "snippet": "Unknown charset",
            "messages": [
                gmail_message(
                    "message-1",
                    subject="Unknown charset",
                    body="Readable despite a bad charset.",
                    content_type="text/plain; charset=x-not-real",
                )
            ],
        },
        status=200,
    )

    source = GmailSource(credentials=DEFAULT_CREDS, config=DEFAULT_CONFIG)
    threads_stream = next(s for s in source.streams() if s.name == "threads")
    records = asyncio.run(drain_stream(threads_stream, SyncMode.FULL_REFRESH))
    assert "Readable despite a bad charset." in records[0].data["_lodge_document_text"]


def _quota_error(status: int = 403):
    import requests

    response = requests.Response()
    response.status_code = status
    response._content = (
        b'{"error": {"code": 403, "message": "Quota exceeded for quota metric '
        b"'Total Query Cost' and limit 'Units per minute per user'\", "
        b'"errors": [{"reason": "rateLimitExceeded"}]}}'
    )
    return requests.HTTPError(response=response)


def test_thread_hydration_waits_out_the_per_user_quota(monkeypatch) -> None:
    """A first sync of a large search must not die at Google's per-minute quota."""
    from backend.core.connectors.sources import gmail as gmail_module
    from backend.core.connectors.sources.gmail import GmailSource
    from backend.core.connectors.sources.http_json import HttpJsonSource

    source = GmailSource(credentials={"access_token": "t"}, config={})
    calls: list[str] = []

    def _fetch(self, spec, cursor=None):
        calls.append(spec.url)
        if len(calls) < 3:
            raise _quota_error()
        return {"id": "t1", "messages": []}

    slept: list[float] = []
    monkeypatch.setattr(HttpJsonSource, "_fetch_page", _fetch)
    monkeypatch.setattr(gmail_module.time, "sleep", slept.append)

    assert source.fetch_thread("t1") == {"id": "t1", "messages": []}
    assert slept == [2, 4]


def test_quota_errors_are_rate_limits_not_permission_drift() -> None:
    from backend.core.connectors.sources.errors import ConnectorErrorKind
    from backend.core.connectors.sources.gmail import GmailSource

    assert GmailSource.categorize_error(_quota_error()).kind == ConnectorErrorKind.RATE_LIMITED
    assert GmailSource.categorize_error(_quota_error(429)).kind == ConnectorErrorKind.RATE_LIMITED


def test_a_plain_forbidden_is_still_permission_drift() -> None:
    import requests

    from backend.core.connectors.sources.errors import ConnectorErrorKind
    from backend.core.connectors.sources.gmail import GmailSource

    response = requests.Response()
    response.status_code = 403
    response._content = b'{"error": {"code": 403, "message": "Delegation denied"}}'
    error = GmailSource.categorize_error(requests.HTTPError(response=response))
    assert error.kind == ConnectorErrorKind.PERMISSION_DRIFT


def _b64(text: str) -> str:
    import base64

    return base64.urlsafe_b64encode(text.encode()).decode().rstrip("=")


def _alternative(plain: str, html: str) -> dict:
    return {
        "mimeType": "multipart/alternative",
        "parts": [
            {"mimeType": "text/plain", "body": {"data": _b64(plain)}},
            {"mimeType": "text/html", "body": {"data": _b64(html)}},
        ],
    }


def test_a_richer_html_part_wins_and_keeps_its_links() -> None:
    """Alert senders put the matched text only in HTML; plain text dropped it."""
    from backend.core.connectors.sources.gmail.documents import _message_body_text

    plain = "Keyword: palantir foundry\nReddit Comments (/r/LegalNews/): 'Big Balls' by No_Ad_1501"
    html = (
        "<p>Keyword: palantir foundry</p><p>Reddit Comments (/r/LegalNews/): "
        '<a href="https://f5bot.com/url?u=post">Big Balls</a> by No_Ad_1501</p>'
        "<pre>Any chance these dudes get pinched and then rat on the whole purpose "
        "of the program which was obviously to install Palantir Foundry?</pre>"
    )
    body = _message_body_text({"payload": _alternative(plain, html)})

    assert "Any chance these dudes get pinched" in body
    assert "Big Balls (https://f5bot.com/url?u=post) by No_Ad_1501" in body


def test_an_ordinary_email_keeps_its_plain_text() -> None:
    from backend.core.connectors.sources.gmail.documents import _message_body_text

    plain = "Hi Mark, the invoice is attached. Thanks, Jordan"
    html = "<p>Hi Mark, the <b>invoice</b> is attached.</p><p>Thanks, Jordan</p>"
    assert _message_body_text({"payload": _alternative(plain, html)}) == plain


def test_a_short_html_excerpt_wins_over_a_plain_part_padded_with_ads() -> None:
    from backend.core.connectors.sources.gmail.documents import _message_body_text

    ad = " ".join(["Context.dev gives agents live web content as clean markdown."] * 20)
    plain = f"Reddit Posts (/r/xy/): 'Stack question' by someone\n\n{ad}"
    html = (
        "<p>Reddit Posts (/r/xy/): "
        '<a href="https://f5bot.com/url?u=p">Stack question</a> by someone</p>'
        "<p>We need to dedupe vendors today.</p>"
        f"<p>{ad}</p>"
    )
    assert "We need to dedupe vendors today." in _message_body_text(
        {"payload": _alternative(plain, html)}
    )
