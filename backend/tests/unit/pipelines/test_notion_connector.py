"""Unit tests for the Notion connector.

Exercises spec/check/discover/read against a mocked Notion HTTP API.
The connector uses Lodge's native HTTP JSON helper, so the tests
prove pagination, auth, version headers, and error handling without
making real Notion API calls.
"""

from __future__ import annotations

import asyncio
import json

import pytest
import responses
from responses import matchers

from backend.core.connectors.sources import SourceRegistry
from backend.core.connectors.sources.base import SyncMode
from backend.core.connectors.sources.errors import ConnectorErrorKind
from backend.core.connectors.sources.notion import NotionSource
from backend.tests.unit.misc._http_json_test_helpers import drain_stream

pytestmark = pytest.mark.unit


_NOTION_BASE = "https://api.notion.com/v1"
_DEFAULT_CONFIG = {"start_date": "2024-01-01T00:00:00.000Z"}
_DEFAULT_CREDS = {"access_token": "sentinel-test-token-not-a-secret"}


def _user(name: str, user_id: str) -> dict:
    return {
        "object": "user",
        "id": user_id,
        "name": name,
        "type": "person",
        "person": {"email": f"{name.lower()}@example.com"},
    }


def _page(title: str, page_id: str, edited_at: str) -> dict:
    return {
        "object": "page",
        "id": page_id,
        "created_time": "2024-01-01T00:00:00.000Z",
        "last_edited_time": edited_at,
        "in_trash": False,
        "archived": False,
        "url": f"https://www.notion.so/{page_id.replace('-', '')}",
        "properties": {
            "title": {
                "id": "title",
                "type": "title",
                "title": [{"plain_text": title}],
            }
        },
    }


# ----------------------------------------------------------------------
# Registry + spec
# ----------------------------------------------------------------------


def test_notion_registers_with_registry() -> None:
    """The eager source import fires the @SourceRegistry.register decorator."""
    cls = SourceRegistry.get("notion")
    assert cls is NotionSource


def test_notion_spec_advertises_oauth_and_credentials() -> None:
    spec = NotionSource.spec()
    assert spec.connector_type == "notion"
    assert spec.display_name == "Notion"
    assert spec.supports_oauth is True
    assert spec.oauth_provider_key == "notion"
    # Top-level config keeps start_date but not credentials.
    assert "start_date" in spec.config_schema["properties"]
    assert "credentials" not in spec.config_schema["properties"]
    # credentials_schema carries the bearer token field marked secret.
    assert spec.credentials_schema["properties"]["access_token"]["x-lodge-secret"] is True


# ----------------------------------------------------------------------
# check_connection — hits GET /users
# ----------------------------------------------------------------------


@responses.activate
def test_check_connection_succeeds_with_valid_token() -> None:
    responses.add(
        responses.GET,
        f"{_NOTION_BASE}/users",
        json={
            "object": "list",
            "results": [_user("Ada", "11111111-1111-1111-1111-111111111111")],
            "has_more": False,
            "next_cursor": None,
        },
        match=[
            matchers.header_matcher({"Authorization": "Bearer sentinel-test-token-not-a-secret"})
        ],
        status=200,
    )

    source = NotionSource(credentials=_DEFAULT_CREDS, config=_DEFAULT_CONFIG)
    ok, reason = source.check_connection()
    assert ok is True
    assert reason is None


@responses.activate
def test_check_connection_fails_on_401_with_terminal_error() -> None:
    responses.add(
        responses.GET,
        f"{_NOTION_BASE}/users",
        json={"object": "error", "status": 401, "code": "unauthorized"},
        status=401,
    )

    source = NotionSource(credentials={"access_token": "bad"}, config=_DEFAULT_CONFIG)
    ok, reason = source.check_connection()
    assert ok is False
    assert reason is not None


# ----------------------------------------------------------------------
# discover — three streams (users, pages, databases)
# ----------------------------------------------------------------------


def test_discover_returns_three_streams() -> None:
    """discover() returns every statically declared stream."""
    source = NotionSource(credentials=_DEFAULT_CREDS, config=_DEFAULT_CONFIG)
    streams = source.streams()
    names = sorted(s.name for s in streams)
    assert names == ["databases", "pages", "users"]


@responses.activate
def test_preview_sync_samples_notion_streams() -> None:
    responses.add(
        responses.GET,
        f"{_NOTION_BASE}/users",
        json={
            "object": "list",
            "results": [_user("Ada", "11111111-1111-1111-1111-111111111111")],
            "has_more": False,
            "next_cursor": None,
        },
        status=200,
    )
    responses.add(
        responses.POST,
        f"{_NOTION_BASE}/search",
        json={
            "object": "list",
            "results": [
                _page(
                    "Onboarding",
                    "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
                    "2024-05-01T12:00:00.000Z",
                )
            ],
            "has_more": False,
            "next_cursor": None,
        },
        status=200,
    )
    responses.add(
        responses.POST,
        f"{_NOTION_BASE}/search",
        json={"object": "list", "results": [], "has_more": False, "next_cursor": None},
        status=200,
    )

    source = NotionSource(credentials=_DEFAULT_CREDS, config=_DEFAULT_CONFIG)
    preview = asyncio.run(
        source.preview_sync(session_factory=lambda: None, connector=None, streams=source.streams())
    )

    assert preview["status"] == "record_preview"
    assert preview["stream_name"] == "3 streams"
    assert preview["totals"]["records_found"] == 2
    assert preview["totals"]["context_count"] == 3
    assert [record["title"] for record in preview["records"]] == ["Ada", "Onboarding"]


# ----------------------------------------------------------------------
# read users stream — full sync, two pages of pagination
# ----------------------------------------------------------------------


@responses.activate
def test_users_stream_paginates_correctly() -> None:
    responses.add(
        responses.GET,
        f"{_NOTION_BASE}/users",
        match=[matchers.query_param_matcher({"page_size": "100"})],
        json={
            "object": "list",
            "results": [
                _user("Ada", "11111111-1111-1111-1111-111111111111"),
                _user("Ben", "22222222-2222-2222-2222-222222222222"),
            ],
            "has_more": True,
            "next_cursor": "cursor-page-2",
        },
        status=200,
    )
    responses.add(
        responses.GET,
        f"{_NOTION_BASE}/users",
        match=[matchers.query_param_matcher({"page_size": "100", "start_cursor": "cursor-page-2"})],
        json={
            "object": "list",
            "results": [_user("Cy", "33333333-3333-3333-3333-333333333333")],
            "has_more": False,
            "next_cursor": None,
        },
        status=200,
    )

    source = NotionSource(credentials=_DEFAULT_CREDS, config=_DEFAULT_CONFIG)
    users_stream = next(s for s in source.streams() if s.name == "users")
    records = asyncio.run(drain_stream(users_stream, SyncMode.FULL_REFRESH))
    names = [r.data["name"] for r in records]
    assert names == ["Ada", "Ben", "Cy"]


# ----------------------------------------------------------------------
# read pages stream — POST /search with body-side pagination
# ----------------------------------------------------------------------


@responses.activate
def test_pages_stream_uses_post_search_with_filter() -> None:
    """The pages stream sends a POST to /search with a JSON body that
    filters to object=page and sorts descending by last_edited_time.
    Pagination uses body-side start_cursor/page_size (not query
    params), per the cursor_pagination_strategy injected into
    body_json. Body assertions run after drain so a failure surfaces
    as a normal AssertionError instead of being swallowed by
    responses' callback wrapper."""
    responses.add(
        responses.POST,
        f"{_NOTION_BASE}/search",
        json={
            "object": "list",
            "results": [
                _page(
                    "Onboarding",
                    "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
                    "2024-05-01T12:00:00.000Z",
                ),
                _page(
                    "Roadmap",
                    "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb",
                    "2024-04-15T09:30:00.000Z",
                ),
            ],
            "has_more": True,
            "next_cursor": "next-page-cursor",
        },
        status=200,
    )
    responses.add(
        responses.POST,
        f"{_NOTION_BASE}/search",
        json={
            "object": "list",
            "results": [
                _page(
                    "Notes",
                    "cccccccc-cccc-cccc-cccc-cccccccccccc",
                    "2024-03-10T18:45:00.000Z",
                )
            ],
            "has_more": False,
            "next_cursor": None,
        },
        status=200,
    )

    source = NotionSource(credentials=_DEFAULT_CREDS, config=_DEFAULT_CONFIG)
    pages_stream = next(s for s in source.streams() if s.name == "pages")
    records = asyncio.run(drain_stream(pages_stream, SyncMode.INCREMENTAL))
    titles = [r.data["properties"]["title"]["title"][0]["plain_text"] for r in records]
    assert titles == ["Onboarding", "Roadmap", "Notes"]

    # Verify the request bodies after the fact so assertion failures
    # are visible to the test runner (responses' add_callback path
    # would swallow them as opaque ConnectionErrors).
    first_body = json.loads(responses.calls[0].request.body)
    assert first_body["filter"] == {"value": "page", "property": "object"}
    assert first_body["sort"] == {
        "timestamp": "last_edited_time",
        "direction": "descending",
    }
    assert first_body["page_size"] == 100
    assert "start_cursor" not in first_body

    second_body = json.loads(responses.calls[1].request.body)
    assert second_body["start_cursor"] == "next-page-cursor"
    assert second_body["page_size"] == 100


@responses.activate
def test_pages_stream_uses_start_date_as_initial_incremental_cutoff() -> None:
    responses.add(
        responses.POST,
        f"{_NOTION_BASE}/search",
        json={
            "object": "list",
            "results": [
                _page(
                    "Fresh",
                    "dddddddd-dddd-dddd-dddd-dddddddddddd",
                    "2024-05-01T12:00:00.000Z",
                ),
                _page(
                    "Too old",
                    "eeeeeeee-eeee-eeee-eeee-eeeeeeeeeeee",
                    "2024-03-31T23:59:59.000Z",
                ),
            ],
            "has_more": True,
            "next_cursor": "should-not-be-requested",
        },
        status=200,
    )
    responses.add(
        responses.POST,
        f"{_NOTION_BASE}/search",
        json={"object": "list", "results": [], "has_more": False, "next_cursor": None},
        status=200,
    )

    source = NotionSource(
        credentials=_DEFAULT_CREDS,
        config={"start_date": "2024-04-01T00:00:00.000Z"},
    )
    pages_stream = next(s for s in source.streams() if s.name == "pages")
    records = asyncio.run(drain_stream(pages_stream, SyncMode.INCREMENTAL))

    titles = [r.data["properties"]["title"]["title"][0]["plain_text"] for r in records]
    assert titles == ["Fresh"]
    assert len(responses.calls) == 1


# ----------------------------------------------------------------------
# Error mapping
# ----------------------------------------------------------------------


def test_categorize_unknown_error_maps_to_unknown_kind() -> None:
    err = NotionSource.categorize_error(ValueError("totally unrelated"))
    assert err.kind == ConnectorErrorKind.UNKNOWN.value
    assert err.is_terminal is False


def test_categorize_network_error_classified_as_network() -> None:
    err = NotionSource.categorize_error(ConnectionError("upstream down"))
    assert err.kind == ConnectorErrorKind.NETWORK.value


# ----------------------------------------------------------------------
# Required headers (Authorization + Notion-Version)
# ----------------------------------------------------------------------


@responses.activate
def test_required_notion_headers_sent_on_every_request() -> None:
    """Every Notion call must carry both ``Authorization: Bearer ...``
    and ``Notion-Version: 2022-06-28``. The version header is critical
    because Notion treats unversioned requests as ambiguous."""
    responses.add(
        responses.GET,
        f"{_NOTION_BASE}/users",
        match=[
            matchers.header_matcher(
                {
                    "Authorization": "Bearer sentinel-test-token-not-a-secret",
                    "Notion-Version": "2022-06-28",
                }
            )
        ],
        json={
            "object": "list",
            "results": [],
            "has_more": False,
            "next_cursor": None,
        },
        status=200,
    )

    source = NotionSource(credentials=_DEFAULT_CREDS, config=_DEFAULT_CONFIG)
    users_stream = next(s for s in source.streams() if s.name == "users")
    asyncio.run(drain_stream(users_stream, SyncMode.FULL_REFRESH))
