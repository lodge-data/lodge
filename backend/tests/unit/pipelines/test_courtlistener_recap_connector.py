"""Tests for the CourtListener RECAP connector."""

from __future__ import annotations

import asyncio
from typing import Any

import httpx
import pytest

from backend.core.connectors.sources.base import SyncMode
from backend.core.connectors.sources.courtlistener_recap import (
    CourtListenerRECAPConfigError,
    CourtListenerRECAPSource,
)
from backend.core.connectors.sources.http_retry import (
    DEFAULT_TRANSIENT_HTTP_STATUS_CODES,
    DEFAULT_TRANSIENT_HTTPX_EXCEPTIONS,
)
from backend.core.connectors.sources.registry import SourceRegistry

pytestmark = pytest.mark.unit

_CREDENTIALS = {"api_token": "test-token"}


def _collect(agen) -> list[Any]:
    async def runner() -> list[Any]:
        return [row async for row in agen]

    return asyncio.run(runner())


def _recap_row(**overrides: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "id": 2974081,
        "description": "Complaint",
        "document_number": "1",
        "attachment_number": 0,
        "date_modified": "2026-05-20T12:00:00Z",
        "plain_text": "This is the filing text.",
        "absolute_url": "https://www.courtlistener.com/docket/1/example/",
    }
    row.update(overrides)
    return row


def test_source_is_registered() -> None:
    assert SourceRegistry.get("courtlistener_recap") is CourtListenerRECAPSource


def test_spec_exposes_broad_recap_resources_and_required_token() -> None:
    spec = CourtListenerRECAPSource.spec()
    assert spec.connector_type == "courtlistener_recap"
    assert spec.display_name == "CourtListener RECAP"
    assert spec.config_schema["properties"]["resource"]["enum"] == [
        "recap_documents",
        "docket_entries",
        "dockets",
        "parties",
        "attorneys",
    ]
    assert spec.credentials_schema["properties"]["api_token"]["x-lodge-secret"] is True
    assert "query_params_json" not in spec.config_schema["properties"]
    assert spec.config_schema["properties"]["docket_id"]["type"] == "integer"
    assert spec.config_schema["properties"]["pacer_doc_ids"]["type"] == "array"
    assert spec.config_schema["properties"]["advanced_filters"]["type"] == "object"
    assert spec.config_schema["properties"]["require_plain_text"]["default"] is False
    assert spec.config_schema["properties"]["request_retry_max_attempts"]["default"] == 5
    assert spec.config_schema["properties"]["request_retry_base_delay_seconds"]["default"] == 2
    assert spec.config_schema["properties"]["request_retry_max_delay_seconds"]["default"] == 60


def test_named_filters_build_courtlistener_query_params() -> None:
    source = CourtListenerRECAPSource(
        credentials=_CREDENTIALS,
        config={
            "resource": "recap_documents",
            "docket_id": 69510553,
            "court_id": "dcd",
            "pacer_doc_ids": ["04505578698", "04505578717"],
            "date_modified_on_or_after": "2026-01-01",
        },
    )

    assert source.normalized_config["query_params"] == {
        "docket_entry__docket": 69510553,
        "docket_entry__docket__court": "dcd",
        "pacer_doc_id__in": "04505578698,04505578717",
        "date_modified__gte": "2026-01-01",
    }


def test_advanced_filters_add_key_value_pairs() -> None:
    source = CourtListenerRECAPSource(
        credentials=_CREDENTIALS,
        config={
            "resource": "dockets",
            "advanced_filters": {
                "filter_1_name": "court",
                "filter_1_value": "dcd",
                "filter_2_name": "date_filed__gte",
                "filter_2_value": "2026-01-01",
            },
        },
    )

    assert source.normalized_config["query_params"] == {
        "court": "dcd",
        "date_filed__gte": "2026-01-01",
    }


@pytest.mark.parametrize(
    "advanced_filters",
    [
        {"filter_1_name": "cursor", "filter_1_value": "abc"},
        {"filter_1_name": "court"},
        {"filter_1_value": "dcd"},
    ],
)
def test_advanced_filters_reject_bad_shapes(advanced_filters: dict[str, str]) -> None:
    with pytest.raises(CourtListenerRECAPConfigError):
        CourtListenerRECAPSource(
            credentials=_CREDENTIALS,
            config={"resource": "dockets", "advanced_filters": advanced_filters},
        )


def test_filter_values_reject_oversized_input() -> None:
    with pytest.raises(CourtListenerRECAPConfigError, match="case_name"):
        CourtListenerRECAPSource(
            credentials=_CREDENTIALS,
            config={"resource": "dockets", "case_name": "x" * 2049},
        )
    with pytest.raises(CourtListenerRECAPConfigError, match="filter_1_name"):
        CourtListenerRECAPSource(
            credentials=_CREDENTIALS,
            config={
                "resource": "dockets",
                "advanced_filters": {
                    "filter_1_name": "x" * 129,
                    "filter_1_value": "dcd",
                },
            },
        )


def test_missing_api_token_is_rejected() -> None:
    with pytest.raises(CourtListenerRECAPConfigError, match="api_token"):
        CourtListenerRECAPSource(credentials={}, config={})


def test_retry_delay_config_rejects_invalid_order() -> None:
    with pytest.raises(CourtListenerRECAPConfigError, match="base_delay"):
        CourtListenerRECAPSource(
            credentials=_CREDENTIALS,
            config={
                "resource": "recap_documents",
                "request_retry_base_delay_seconds": 30,
                "request_retry_max_delay_seconds": 5,
            },
        )


def test_fetch_page_uses_shared_transient_retry_policy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, Any] = {}

    def fake_request(client: httpx.Client, method: str, url: str, **kwargs: Any) -> httpx.Response:
        del client
        captured["method"] = method
        captured["url"] = url
        captured.update(kwargs)
        return httpx.Response(
            200,
            json={"next": None, "results": []},
            request=httpx.Request(method, url),
        )

    monkeypatch.setattr(
        "backend.core.connectors.sources.courtlistener_recap.source.httpx_request_with_retries",
        fake_request,
    )

    source = CourtListenerRECAPSource(
        credentials=_CREDENTIALS,
        config={
            "resource": "recap_documents",
            "request_retry_max_attempts": 7,
            "request_retry_base_delay_seconds": 3,
            "request_retry_max_delay_seconds": 20,
        },
    )
    payload = source.fetch_page_sync(
        "https://www.courtlistener.com/api/rest/v4/recap-documents/",
        {"page_size": 100},
    )

    assert payload == {"next": None, "results": []}
    assert captured["method"] == "GET"
    assert captured["url"] == "https://www.courtlistener.com/api/rest/v4/recap-documents/"
    assert captured["params"] == {"page_size": 100}
    assert captured["max_attempts"] == 7
    assert captured["base_delay_seconds"] == 3.0
    assert captured["max_delay_seconds"] == 20.0
    assert captured["retry_status_codes"] == DEFAULT_TRANSIENT_HTTP_STATUS_CODES
    assert captured["retry_exceptions"] == DEFAULT_TRANSIENT_HTTPX_EXCEPTIONS


def test_stream_emits_plain_text_document(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = CourtListenerRECAPSource(
        credentials=_CREDENTIALS,
        config={
            "resource": "recap_documents",
            "docket_id": 69510553,
            "max_records_per_sync": 10,
        },
    )
    calls: list[tuple[str, dict[str, Any] | None]] = []

    def fake_fetch(url: str, params: dict[str, Any] | None) -> dict[str, Any]:
        calls.append((url, params))
        return {"next": None, "results": [_recap_row()]}

    monkeypatch.setattr(source, "fetch_page_sync", fake_fetch)

    records = _collect(
        source.streams()[0].read_records(sync_mode=SyncMode.FULL_REFRESH, stream_state=None)
    )

    assert calls == [
        (
            "https://www.courtlistener.com/api/rest/v4/recap-documents/",
            {"docket_entry__docket": 69510553, "page_size": 100},
        )
    ]
    data = records[0].data
    assert data["lodge_record_id"] == "recap_documents:2974081"
    assert data["_lodge_document_title"] == "Document 1: Complaint"
    assert "This is the filing text." in data["_lodge_document_text"]


def test_stream_can_skip_metadata_only_recap_documents(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = CourtListenerRECAPSource(
        credentials=_CREDENTIALS,
        config={
            "resource": "recap_documents",
            "require_plain_text": True,
            "max_records_per_sync": 10,
        },
    )

    def fake_fetch(url: str, params: dict[str, Any] | None) -> dict[str, Any]:
        del url, params
        return {
            "next": None,
            "results": [
                _recap_row(id=1, plain_text=""),
                _recap_row(id=2, plain_text="Actual filing text."),
                _recap_row(id=3, plain_text=None),
            ],
        }

    monkeypatch.setattr(source, "fetch_page_sync", fake_fetch)

    records = _collect(
        source.streams()[0].read_records(sync_mode=SyncMode.FULL_REFRESH, stream_state=None)
    )

    assert [record.data["lodge_record_id"] for record in records] == ["recap_documents:2"]
    assert "Actual filing text." in records[0].data["_lodge_document_text"]


def test_stream_supports_non_document_recap_resources(monkeypatch: pytest.MonkeyPatch) -> None:
    source = CourtListenerRECAPSource(
        credentials=_CREDENTIALS,
        config={
            "resource": "dockets",
            "court_id": "dcd",
            "max_records_per_sync": 10,
        },
    )

    def fake_fetch(url: str, params: dict[str, Any] | None) -> dict[str, Any]:
        assert url == "https://www.courtlistener.com/api/rest/v4/dockets/"
        assert params == {"court": "dcd", "page_size": 100}
        return {
            "next": None,
            "results": [
                {
                    "id": 69510553,
                    "case_name": "Lively v. Wayfarer Studios LLC",
                    "docket_number": "1:24-cv-00001",
                    "date_modified": "2026-05-20T12:00:00Z",
                }
            ],
        }

    monkeypatch.setattr(source, "fetch_page_sync", fake_fetch)
    records = _collect(
        source.streams()[0].read_records(sync_mode=SyncMode.FULL_REFRESH, stream_state=None)
    )

    assert records[0].data["lodge_record_id"] == "dockets:69510553"
    assert records[0].data["_lodge_document_title"] == (
        "Lively v. Wayfarer Studios LLC (1:24-cv-00001)"
    )
    assert (
        '"case_name": "Lively v. Wayfarer Studios LLC"' in records[0].data["_lodge_document_text"]
    )


def test_stream_follows_courtlistener_pagination(monkeypatch: pytest.MonkeyPatch) -> None:
    source = CourtListenerRECAPSource(
        credentials=_CREDENTIALS,
        config={"resource": "recap_documents", "max_records_per_sync": 10},
    )
    seen_urls: list[str] = []

    def fake_fetch(url: str, params: dict[str, Any] | None) -> dict[str, Any]:
        seen_urls.append(url)
        if len(seen_urls) == 1:
            assert params == {"page_size": 100}
            return {
                "next": "https://www.courtlistener.com/api/rest/v4/recap-documents/?cursor=abc",
                "results": [_recap_row(id=1, date_modified="2026-05-20T12:00:00Z")],
            }
        assert params is None
        return {
            "next": None,
            "results": [_recap_row(id=2, date_modified="2026-05-21T12:00:00Z")],
        }

    monkeypatch.setattr(source, "fetch_page_sync", fake_fetch)

    records = _collect(
        source.streams()[0].read_records(sync_mode=SyncMode.FULL_REFRESH, stream_state=None)
    )

    assert [record.data["lodge_record_id"] for record in records] == [
        "recap_documents:1",
        "recap_documents:2",
    ]
    assert seen_urls == [
        "https://www.courtlistener.com/api/rest/v4/recap-documents/",
        "https://www.courtlistener.com/api/rest/v4/recap-documents/?cursor=abc",
    ]


def test_stream_rejects_unsafe_pagination_url(monkeypatch: pytest.MonkeyPatch) -> None:
    source = CourtListenerRECAPSource(
        credentials=_CREDENTIALS, config={"resource": "recap_documents"}
    )

    def fake_fetch(url: str, params: dict[str, Any] | None) -> dict[str, Any]:
        del url, params
        return {
            "next": "https://evil.example/api/rest/v4/recap-documents/?cursor=abc",
            "results": [],
        }

    monkeypatch.setattr(source, "fetch_page_sync", fake_fetch)

    with pytest.raises(CourtListenerRECAPConfigError):
        _collect(source.streams()[0].read_records(SyncMode.FULL_REFRESH, None))


def test_incremental_stream_skips_older_modified_records(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = CourtListenerRECAPSource(
        credentials=_CREDENTIALS,
        config={"resource": "recap_documents", "max_records_per_sync": 10},
    )
    seen_params: list[dict[str, Any] | None] = []

    def fake_fetch(url: str, params: dict[str, Any] | None) -> dict[str, Any]:
        del url
        seen_params.append(params)
        return {
            "next": None,
            "results": [
                _recap_row(id=1, date_modified="2026-05-20T12:00:00Z"),
                _recap_row(id=2, date_modified="2026-05-22T12:00:00Z"),
            ],
        }

    monkeypatch.setattr(source, "fetch_page_sync", fake_fetch)

    records = _collect(
        source.streams()[0].read_records(
            SyncMode.INCREMENTAL,
            {"date_modified": "2026-05-21T00:00:00+00:00"},
        )
    )

    assert [record.data["lodge_record_id"] for record in records] == ["recap_documents:2"]
    assert seen_params == [
        {
            "page_size": 100,
            "date_modified__gt": "2026-05-21T00:00:00+00:00",
        }
    ]


def test_check_connection_uses_optional_auth_token(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, Any] = {}

    def fake_request(client: httpx.Client, method: str, url: str, **kwargs: Any) -> httpx.Response:
        del client
        captured["method"] = method
        captured["url"] = url
        captured["params"] = kwargs.get("params")
        return httpx.Response(
            200, json={"next": None, "results": []}, request=httpx.Request(method, url)
        )

    monkeypatch.setattr(
        "backend.core.connectors.sources.courtlistener_recap.source.httpx_request_with_retries",
        fake_request,
    )

    source = CourtListenerRECAPSource(
        credentials={"api_token": "abc123"},
        config={"resource": "parties", "docket_id": 123},
    )
    ok, reason = source.check_connection()

    assert ok is True
    assert reason is None
    assert captured["method"] == "GET"
    assert captured["url"] == "https://www.courtlistener.com/api/rest/v4/parties/"
    assert captured["params"] == {"docket": 123, "page_size": 1}
