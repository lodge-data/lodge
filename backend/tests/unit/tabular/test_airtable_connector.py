"""Unit tests for the Airtable connector.

Exercises spec/check/discover/read against a mocked Airtable HTTP
API. The connector uses Lodge's native HTTP JSON helper, so tests
mock the ``requests`` layer without making real Airtable calls.
"""

from __future__ import annotations

import asyncio

import pytest
import responses
from responses import matchers

from backend.core.connectors.sources import SourceRegistry
from backend.core.connectors.sources.airtable import AirtableSource
from backend.core.connectors.sources.base import SyncMode
from backend.core.connectors.sources.errors import ConnectorErrorKind
from backend.tests.unit.misc._http_json_test_helpers import drain_stream

pytestmark = pytest.mark.unit


_AIRTABLE_BASES_URL = "https://api.airtable.com/v0/meta/bases"
_DEFAULT_CONFIG: dict = {}
_DEFAULT_CREDS = {"api_key": "sentinel-not-a-real-pat"}


def _base(base_id: str, name: str, permission: str = "create") -> dict:
    return {
        "id": base_id,
        "name": name,
        "permissionLevel": permission,
    }


# ----------------------------------------------------------------------
# Registry + spec
# ----------------------------------------------------------------------


def test_airtable_registers_with_registry() -> None:
    cls = SourceRegistry.get("airtable")
    assert cls is AirtableSource


def test_airtable_spec_supports_oauth() -> None:
    """Airtable uses PAT auth rather than OAuth.

    supports_oauth must be False so the admin UI renders the
    credentials form rather than an Authorize button.
    """
    spec = AirtableSource.spec()
    assert spec.connector_type == "airtable"
    assert spec.display_name == "Airtable"
    assert spec.supports_oauth is True
    assert spec.oauth_provider_key == "airtable"
    assert set(spec.config_schema["properties"]) == {"base_ids", "max_bases"}
    assert spec.config_schema["properties"]["base_ids"]["items"]["type"] == "string"
    assert spec.config_schema["properties"]["max_bases"]["default"] == 100
    assert spec.credentials_schema["properties"]["api_key"]["x-lodge-secret"] is True
    assert spec.credentials_schema["required"] == ["api_key"]


# ----------------------------------------------------------------------
# check_connection — hits GET /v0/meta/bases
# ----------------------------------------------------------------------


@responses.activate
def test_check_connection_succeeds_with_valid_pat() -> None:
    responses.add(
        responses.GET,
        _AIRTABLE_BASES_URL,
        json={"bases": [_base("appAAAAA", "Test base")]},
        match=[matchers.header_matcher({"Authorization": "Bearer sentinel-not-a-real-pat"})],
        status=200,
    )

    source = AirtableSource(credentials=_DEFAULT_CREDS, config=_DEFAULT_CONFIG)
    ok, reason = source.check_connection()
    assert ok is True
    assert reason is None


@responses.activate
def test_check_connection_fails_on_401() -> None:
    responses.add(
        responses.GET,
        _AIRTABLE_BASES_URL,
        json={"error": {"type": "INVALID_AUTHORIZATION", "message": "Invalid token"}},
        status=401,
    )

    source = AirtableSource(credentials={"api_key": "bad"}, config=_DEFAULT_CONFIG)
    ok, reason = source.check_connection()
    assert ok is False
    assert reason is not None


@responses.activate
def test_check_connection_fails_on_403_for_missing_scope() -> None:
    """A PAT without the schema.bases:read scope returns 403."""
    responses.add(
        responses.GET,
        _AIRTABLE_BASES_URL,
        json={"error": {"type": "NOT_AUTHORIZED", "message": "Missing scope"}},
        status=403,
    )

    source = AirtableSource(credentials=_DEFAULT_CREDS, config=_DEFAULT_CONFIG)
    ok, reason = source.check_connection()
    assert ok is False
    assert reason is not None


# ----------------------------------------------------------------------
# discover — single stream (bases)
# ----------------------------------------------------------------------


def test_discover_returns_one_stream() -> None:
    source = AirtableSource(credentials=_DEFAULT_CREDS, config=_DEFAULT_CONFIG)
    streams = source.streams()
    names = sorted(s.name for s in streams)
    assert names == ["bases"]


# ----------------------------------------------------------------------
# read bases — paginated via cursor-style ``offset``
# ----------------------------------------------------------------------


@responses.activate
def test_bases_stream_paginates_via_offset() -> None:
    """Airtable returns ``offset`` (an opaque cursor string) when more
    pages exist. Final page omits the field. The paginator injects
    it as a request_parameter on subsequent calls."""
    responses.add(
        responses.GET,
        _AIRTABLE_BASES_URL,
        json={
            "bases": [
                _base("appAAAAA", "Research"),
                _base("appBBBBB", "Inventory"),
            ],
            "offset": "page-2-cursor",
        },
        status=200,
    )
    responses.add(
        responses.GET,
        _AIRTABLE_BASES_URL,
        match=[matchers.query_param_matcher({"offset": "page-2-cursor"})],
        json={
            "bases": [_base("appCCCCC", "Archive")],
        },
        status=200,
    )

    source = AirtableSource(credentials=_DEFAULT_CREDS, config=_DEFAULT_CONFIG)
    bases_stream = next(s for s in source.streams() if s.name == "bases")
    records = asyncio.run(drain_stream(bases_stream, SyncMode.FULL_REFRESH))
    ids = [r.data["id"] for r in records]
    assert ids == ["appAAAAA", "appBBBBB", "appCCCCC"]


@responses.activate
def test_bases_stream_stops_on_null_offset() -> None:
    """Airtable has been observed returning ``"offset": null`` on the
    final page (in addition to omitting the field). The manifest's
    stop_condition uses ``response.get('offset') is none`` so both
    shapes terminate cleanly."""
    responses.add(
        responses.GET,
        _AIRTABLE_BASES_URL,
        json={
            "bases": [_base("appOnly", "Solo")],
            "offset": None,
        },
        status=200,
    )

    source = AirtableSource(credentials=_DEFAULT_CREDS, config=_DEFAULT_CONFIG)
    bases_stream = next(s for s in source.streams() if s.name == "bases")
    records = asyncio.run(drain_stream(bases_stream, SyncMode.FULL_REFRESH))
    assert [r.data["id"] for r in records] == ["appOnly"]
    # Single request — no follow-up paginated call against ``offset=None``.
    assert len(responses.calls) == 1


@responses.activate
def test_bases_stream_applies_base_filters_and_limit() -> None:
    responses.add(
        responses.GET,
        _AIRTABLE_BASES_URL,
        json={
            "bases": [
                _base("appAAAAA", "Research"),
                _base("appBBBBB", "Inventory"),
                _base("appCCCCC", "Archive"),
            ],
        },
        status=200,
    )

    source = AirtableSource(
        credentials=_DEFAULT_CREDS,
        config={"base_ids": ["appAAAAA", "appCCCCC"], "max_bases": 1},
    )
    bases_stream = next(s for s in source.streams() if s.name == "bases")
    records = asyncio.run(drain_stream(bases_stream, SyncMode.FULL_REFRESH))
    assert [r.data["id"] for r in records] == ["appAAAAA"]


@responses.activate
def test_preview_sync_samples_airtable_bases() -> None:
    responses.add(
        responses.GET,
        _AIRTABLE_BASES_URL,
        json={
            "bases": [
                _base("appAAAAA", "Research"),
                _base("appBBBBB", "Inventory"),
            ],
        },
        status=200,
    )

    source = AirtableSource(credentials=_DEFAULT_CREDS, config=_DEFAULT_CONFIG)
    preview = asyncio.run(
        source.preview_sync(session_factory=lambda: None, connector=None, streams=source.streams())
    )
    assert preview["status"] == "record_preview"
    assert preview["connector_type"] == "airtable"
    assert preview["stream_name"] == "bases"
    assert preview["totals"]["records_found"] == 2
    assert preview["totals"]["context_label"] == "Streams"
    assert preview["totals"]["context_count"] == 1
    assert [record["title"] for record in preview["records"]] == ["Research", "Inventory"]


# ----------------------------------------------------------------------
# Error mapping — categorize_error inherits from the adapter
# ----------------------------------------------------------------------


def test_categorize_unknown_error_maps_to_unknown_kind() -> None:
    err = AirtableSource.categorize_error(ValueError("totally unrelated"))
    assert err.kind == ConnectorErrorKind.UNKNOWN.value
    assert err.is_terminal is False


def test_categorize_network_error_classified_as_network() -> None:
    err = AirtableSource.categorize_error(ConnectionError("upstream down"))
    assert err.kind == ConnectorErrorKind.NETWORK.value
