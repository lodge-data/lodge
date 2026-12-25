"""A deleted Gmail label is skipped; the other labels still sync."""

from __future__ import annotations

import asyncio

import pytest
import requests
import responses
from responses import matchers

from backend.core.connectors.sources.base import SyncMode
from backend.core.connectors.sources.errors import ConnectorErrorKind
from backend.core.connectors.sources.gmail import GmailLabelsUnreadable, GmailSource
from backend.tests.unit.operations._gmail_connector_test_helpers import (
    DEFAULT_CREDS,
    GMAIL_BASE,
    add_gmail_thread_detail,
    gmail_label,
    gmail_thread,
)
from backend.tests.unit.misc._http_json_test_helpers import drain_stream

pytestmark = pytest.mark.unit


def mailbox_labels(*ids: str, status: int = 200) -> None:
    responses.add(
        responses.GET,
        f"{GMAIL_BASE}/labels",
        json={"labels": [gmail_label(value, value) for value in ids]},
        status=status,
    )


def sync(source: GmailSource) -> list[str]:
    stream = next(s for s in source.streams() if s.name == "threads")
    records = asyncio.run(drain_stream(stream, SyncMode.FULL_REFRESH))
    return [r.data["id"] for r in records]


def source_with(*label_ids: str) -> GmailSource:
    return GmailSource(credentials=DEFAULT_CREDS, config={"label_ids": list(label_ids)})


@responses.activate
def test_deleted_label_is_skipped_and_the_rest_are_queried() -> None:
    mailbox_labels("INBOX", "Label_1")
    threads = responses.add(
        responses.GET,
        f"{GMAIL_BASE}/threads",
        match=[
            matchers.query_param_matcher({"maxResults": "100", "labelIds": ["INBOX", "Label_1"]})
        ],
        json={"threads": [gmail_thread("thread-1", "Hello")]},
    )
    add_gmail_thread_detail("thread-1")
    source = source_with("INBOX", "Label_gone", "Label_1")
    assert sync(source) == ["thread-1"]
    assert threads.call_count == 1
    skipped = list(source.skipped_items)
    assert [(s.kind, s.item) for s in skipped] == [("Gmail label", "Label_gone")]


@responses.activate
def test_every_label_deleted_still_fails_as_config_invalid() -> None:
    mailbox_labels("INBOX")
    source = source_with("Label_a", "Label_b")
    with pytest.raises(GmailLabelsUnreadable, match="Label_a, Label_b") as raised:
        sync(source)
    error = source.categorize_error(raised.value)
    assert error.kind == ConnectorErrorKind.CONFIG_INVALID.value
    assert "Label_a" in (error.message or "")


@responses.activate
def test_no_labels_chosen_does_not_list_labels() -> None:
    responses.add(
        responses.GET,
        f"{GMAIL_BASE}/threads",
        json={"threads": [gmail_thread("thread-1", "Hello")]},
    )
    add_gmail_thread_detail("thread-1")
    assert sync(GmailSource(credentials=DEFAULT_CREDS, config={})) == ["thread-1"]
    assert [call.request.url for call in responses.calls if "/labels" in call.request.url] == []


@responses.activate
@pytest.mark.parametrize("status", [401, 429, 500, 503])
def test_label_list_failures_still_raise(status: int) -> None:
    responses.add(responses.GET, f"{GMAIL_BASE}/labels", json={"error": {}}, status=status)
    source = source_with("INBOX")
    with (
        pytest.raises(requests.HTTPError) as raised,
        pytest.MonkeyPatch.context() as patch,
    ):
        patch.setattr("backend.core.connectors.sources.gmail._RATE_LIMIT_BACKOFF_SECONDS", ())
        sync(source)
    assert raised.value.response.status_code == status
    assert len(source.skipped_items) == 0


@responses.activate
def test_thread_list_server_error_still_raises_for_existing_labels() -> None:
    mailbox_labels("INBOX")
    responses.add(responses.GET, f"{GMAIL_BASE}/threads", json={"error": {}}, status=503)
    source = source_with("INBOX")
    with pytest.raises(requests.HTTPError):
        sync(source)
    assert len(source.skipped_items) == 0


@responses.activate
def test_preview_queries_only_the_labels_that_still_exist_and_names_the_deleted_one() -> None:
    mailbox_labels("INBOX")
    threads = responses.add(
        responses.GET,
        f"{GMAIL_BASE}/threads",
        match=[matchers.query_param_matcher({"maxResults": "10", "labelIds": "INBOX"})],
        json={"threads": [gmail_thread("thread-1", "Hello")], "resultSizeEstimate": 1},
    )
    source = source_with("INBOX", "Label_gone")

    preview = asyncio.run(source.preview_sync(session_factory=None, connector=None, streams=[]))

    assert threads.call_count == 1
    assert len(responses.calls) == 2
    assert preview["query"]["label_ids"] == ["INBOX"]
    assert preview["warnings"][0].startswith("Skipped Gmail label Label_gone.")
