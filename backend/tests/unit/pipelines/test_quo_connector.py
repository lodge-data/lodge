"""Quo pagination, conversation traversal, and provider safety."""

from types import SimpleNamespace
from unittest.mock import AsyncMock
from urllib.parse import parse_qs, urlsplit

import pytest

from backend.core.connectors.runtime import SyncCancelledError
from backend.core.connectors.sources import SourceRegistry, manufacturing_api
from backend.core.connectors.sources.manufacturing_api import ManufacturingApiError
from backend.core.connectors.sources.quo import QuoSource


def make_source(**config):
    return QuoSource({"api_key": "fixture-key"}, config)


@pytest.mark.asyncio
async def test_messages_page_conversations_and_group_participants():
    source = make_source()
    source.get = AsyncMock(
        side_effect=[
            {
                "data": [
                    {
                        "id": "CN1",
                        "phoneNumberId": "PN1",
                        "participants": ["+15550000001", "+15550000002"],
                    }
                ],
                "nextPageToken": "next",
            },
            {"data": [{"id": "M1", "text": "a" * 20000}], "nextPageToken": "more"},
            {"data": [{"id": "M2"}], "nextPageToken": None},
            {
                "data": [{"id": "CN2", "phoneNumberId": "PN1", "participants": ["Anonymous"]}],
                "nextPageToken": None,
            },
        ]
    )
    rows = [row async for row in source.records("messages")]
    assert [r["id"] for r in rows] == ["M1", "M2"]
    assert rows[0]["text"] == "a" * 20000
    urls = [call.args[0] for call in source.get.call_args_list]
    assert parse_qs(urlsplit(urls[1]).query)["participants"] == ["+15550000001", "+15550000002"]
    assert parse_qs(urlsplit(urls[2]).query)["pageToken"] == ["more"]
    assert parse_qs(urlsplit(urls[3]).query)["pageToken"] == ["next"]
    assert "1 conversation(s)" in source.sync_warnings[0]["message"]


@pytest.mark.asyncio
async def test_calls_include_full_details_and_warn_for_groups():
    source = make_source(include_call_details=True)
    source.get = AsyncMock(
        side_effect=[
            {
                "data": [
                    {"id": "CN1", "phoneNumberId": "PN1", "participants": ["+15550000001"]},
                    {
                        "id": "CN2",
                        "phoneNumberId": "PN1",
                        "participants": ["+15550000001", "+15550000002"],
                    },
                ],
                "nextPageToken": None,
            },
            {"data": [{"id": "AC1"}], "nextPageToken": None},
            {"data": {"callId": "AC1", "dialogue": [{"content": "full transcript"}]}},
            {"data": {"callId": "AC1", "summary": ["full summary"]}},
        ]
    )
    rows = [row async for row in source.records("calls")]
    assert rows[0]["_lodge_transcript"]["dialogue"][0]["content"] == "full transcript"
    assert rows[0]["_lodge_summary"]["summary"] == ["full summary"]
    assert source.sync_warnings[0]["code"] == "quo_calls_unsupported_conversations"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "payloads",
    [
        [{"data": []}],
        [{"data": [], "nextPageToken": "same"}, {"data": [], "nextPageToken": "same"}],
        [{"data": ["invalid"], "nextPageToken": None}],
    ],
)
async def test_invalid_or_repeated_page_fails(payloads):
    source = make_source()
    source.get = AsyncMock(side_effect=payloads)
    with pytest.raises(ManufacturingApiError):
        _ = [row async for row in source.records("contacts")]


@pytest.mark.asyncio
async def test_cancellation_stops_before_request():
    source = make_source()
    source.set_cancel_checker(lambda: True)
    with pytest.raises(SyncCancelledError):
        _ = [row async for row in source.records("phone_numbers")]


def test_registry_credentials_transport_and_redaction(monkeypatch):
    source = make_source()
    assert SourceRegistry.get("quo") is QuoSource
    assert source.spec().credentials_schema["properties"]["api_key"]["x-lodge-secret"]
    assert source.api.headers["Authorization"] == "fixture-key"
    assert "fixture-key" not in repr(source)
    monkeypatch.setattr(manufacturing_api, "is_public_http_url", lambda _: True)
    assert source.api.authorizes("https://api.quo.com/v1/contacts")
    assert not source.api.authorizes("https://evil.invalid/v1/contacts")
    assert not source.api.authorizes("https://api.quo.com/v1-evil/contacts")
    requests = []

    def fetch(url, **kwargs):
        requests.append(kwargs)
        return SimpleNamespace(status=302, body=b"fixture-key", headers={}, truncated=False)

    monkeypatch.setattr(manufacturing_api, "fetch", fetch)
    with pytest.raises(ManufacturingApiError) as error:
        source.api.get("https://api.quo.com/v1/contacts")
    assert "fixture-key" not in str(error.value)
    assert requests[0]["max_redirects"] == 0


def test_invalid_credentials_and_config():
    with pytest.raises(ValueError):
        QuoSource({"api_key": "bad\nkey"}, {})
    with pytest.raises(ValueError):
        make_source(include_call_details="false")


@pytest.mark.asyncio
async def test_missing_task_continuation_fails_when_count_is_incomplete():
    source = make_source()
    source.get = AsyncMock(return_value={"data": [{"taskId": "TK1"}], "totalItems": 2})
    with pytest.raises(ManufacturingApiError, match="incomplete"):
        _ = [row async for row in source.records("tasks")]


@pytest.mark.asyncio
async def test_call_details_must_match_call():
    source = make_source(include_call_details=True)
    source.get = AsyncMock(return_value={"data": {"callId": "other"}})
    with pytest.raises(ManufacturingApiError, match="different call"):
        await source._call_details({"id": "AC1"}, "AC1")


@pytest.mark.asyncio
async def test_rate_limit_retries_and_reports_provider_delay():
    from unittest.mock import Mock

    source = make_source()
    source.api.get = Mock(
        side_effect=[
            ManufacturingApiError("API returned HTTP 429", status=429, retry_after=0),
            {"data": []},
        ]
    )
    progress = []
    source.set_progress_reporter(progress.append)
    assert await source.get("https://api.quo.com/v1/phone-numbers") == {"data": []}
    assert source.api.get.call_count == 2
    assert progress == [{"phase": "rate_limited", "retry_after_seconds": 0}]
