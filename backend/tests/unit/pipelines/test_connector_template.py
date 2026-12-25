"""Tests for the copyable minimal HTTP connector template."""

from __future__ import annotations

import asyncio
from typing import Any, Optional

import pytest
import responses
from responses import matchers

from backend.core.connectors.sources.base import Stream, StreamRecord, SyncMode
from backend.core.connectors.sources.registry import SourceRegistry, _SourceRegistry
from backend.core.connectors.templates.minimal_http_connector import (
    TEMPLATE_INCIDENTS_URL,
    MinimalHttpConnectorConfigError,
    MinimalHttpConnectorSource,
)

pytestmark = pytest.mark.unit


_CREDS = {"api_key": "template-test-token"}
_CONFIG = {"workspace_id": "acme-research", "since": "2026-01-01", "max_records": 100}


async def _drain(
    stream: Stream,
    sync_mode: SyncMode,
    stream_state: Optional[dict[str, Any]] = None,
) -> list[StreamRecord]:
    return [record async for record in stream.read_records(sync_mode, stream_state)]


def _incident(incident_id: str, title: str, updated_at: str) -> dict[str, str]:
    return {
        "id": incident_id,
        "title": title,
        "updated_at": updated_at,
        "status": "open",
    }


def test_template_registers_against_fresh_registry() -> None:
    registry = _SourceRegistry()

    registry.register(MinimalHttpConnectorSource)

    assert registry.get("minimal_http_template") is MinimalHttpConnectorSource
    assert MinimalHttpConnectorSource.preview_output_kinds({}) == ("documents",)


def test_template_is_not_exposed_in_production_registry() -> None:
    assert "minimal_http_template" not in SourceRegistry.list_types()


def test_template_spec_declares_config_and_secret_credentials() -> None:
    spec = MinimalHttpConnectorSource.spec()

    assert spec.connector_type == "minimal_http_template"
    assert spec.supports_oauth is False
    assert set(spec.config_schema["properties"]) == {"workspace_id", "since", "max_records"}
    assert spec.config_schema["required"] == ["workspace_id"]
    assert spec.credentials_schema["required"] == ["api_key"]
    assert spec.credentials_schema["properties"]["api_key"]["x-lodge-secret"] is True


@pytest.mark.parametrize(
    ("credentials", "config", "message"),
    [
        ({}, _CONFIG, "api_key must be a non-empty string"),
        (_CREDS, {}, "workspace_id must be a non-empty string"),
        (_CREDS, {**_CONFIG, "max_records": 0}, "max_records must be between"),
    ],
)
def test_template_validates_operator_input(
    credentials: dict[str, Any],
    config: dict[str, Any],
    message: str,
) -> None:
    with pytest.raises(MinimalHttpConnectorConfigError, match=message):
        MinimalHttpConnectorSource(credentials=credentials, config=config)


@responses.activate
def test_template_check_connection_uses_auth_and_config_scope() -> None:
    responses.add(
        responses.GET,
        TEMPLATE_INCIDENTS_URL,
        json={
            "data": [_incident("inc-1", "Login issue", "2026-05-01T00:00:00Z")],
            "has_more": False,
        },
        match=[
            matchers.header_matcher({"Authorization": "Bearer template-test-token"}),
            matchers.query_param_matcher(
                {
                    "limit": "100",
                    "workspace_id": "acme-research",
                    "since": "2026-01-01",
                }
            ),
        ],
        status=200,
    )

    source = MinimalHttpConnectorSource(credentials=_CREDS, config=_CONFIG)

    ok, reason = source.check_connection()

    assert ok is True
    assert reason is None


@responses.activate
def test_template_check_connection_returns_user_safe_failure() -> None:
    responses.add(
        responses.GET,
        TEMPLATE_INCIDENTS_URL,
        json={"error": "unauthorized"},
        status=401,
    )
    source = MinimalHttpConnectorSource(credentials=_CREDS, config=_CONFIG)

    ok, reason = source.check_connection()

    assert ok is False
    assert reason is not None
    assert "401" in reason
    assert _CREDS["api_key"] not in reason


@responses.activate
def test_template_stream_paginates_and_respects_max_records() -> None:
    responses.add(
        responses.GET,
        TEMPLATE_INCIDENTS_URL,
        json={
            "data": [
                _incident("inc-1", "Login issue", "2026-05-01T00:00:00Z"),
                _incident("inc-2", "Export issue", "2026-05-02T00:00:00Z"),
            ],
            "has_more": True,
            "next_cursor": "page-2",
        },
        status=200,
    )
    responses.add(
        responses.GET,
        TEMPLATE_INCIDENTS_URL,
        match=[
            matchers.query_param_matcher(
                {
                    "limit": "100",
                    "workspace_id": "acme-research",
                    "since": "2026-01-01",
                    "cursor": "page-2",
                }
            )
        ],
        json={
            "data": [_incident("inc-3", "Sync issue", "2026-05-03T00:00:00Z")],
            "has_more": False,
        },
        status=200,
    )

    source = MinimalHttpConnectorSource(
        credentials=_CREDS,
        config={**_CONFIG, "max_records": 2},
    )
    stream = source.streams()[0]

    records = asyncio.run(_drain(stream, SyncMode.FULL_REFRESH))

    assert [record.data["id"] for record in records] == ["inc-1", "inc-2"]
    assert len(responses.calls) == 1


@responses.activate
def test_template_incremental_stream_skips_records_at_or_before_cursor() -> None:
    responses.add(
        responses.GET,
        TEMPLATE_INCIDENTS_URL,
        json={
            "data": [
                _incident("inc-3", "Sync issue", "2026-05-03T00:00:00Z"),
                _incident("inc-2", "Export issue", "2026-05-02T00:00:00Z"),
                _incident("inc-1", "Login issue", "2026-05-01T00:00:00Z"),
            ],
            "has_more": True,
            "next_cursor": "older-page",
        },
        status=200,
    )

    source = MinimalHttpConnectorSource(credentials=_CREDS, config=_CONFIG)
    stream = source.streams()[0]

    records = asyncio.run(
        _drain(stream, SyncMode.INCREMENTAL, {"updated_at": "2026-05-02T00:00:00Z"})
    )
    next_state = stream.get_updated_state({"updated_at": "2026-05-02T00:00:00Z"}, records[0].data)

    assert [record.data["id"] for record in records] == ["inc-3"]
    assert next_state == {"updated_at": "2026-05-03T00:00:00Z"}
    assert len(responses.calls) == 1


@responses.activate
def test_template_preview_sync_returns_bounded_record_preview() -> None:
    responses.add(
        responses.GET,
        TEMPLATE_INCIDENTS_URL,
        json={
            "data": [
                _incident("inc-1", "Login issue", "2026-05-01T00:00:00Z"),
                _incident("inc-2", "Export issue", "2026-05-02T00:00:00Z"),
            ],
            "has_more": False,
        },
        status=200,
    )

    source = MinimalHttpConnectorSource(credentials=_CREDS, config=_CONFIG)
    preview = asyncio.run(
        source.preview_sync(session_factory=lambda: None, connector=None, streams=source.streams())
    )

    assert preview["status"] == "record_preview"
    assert preview["connector_type"] == "minimal_http_template"
    assert preview["totals"]["records_found"] == 2
    assert [record["title"] for record in preview["records"]] == [
        "Login issue",
        "Export issue",
    ]
