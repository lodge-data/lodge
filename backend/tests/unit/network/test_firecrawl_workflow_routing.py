"""Automation Builder routing for Firecrawl structured extraction."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from backend.core.agent.workflow_automation.connector_capabilities import (
    native_extraction_routing_error,
    workflow_connector_execution_capabilities,
)


def _connector(**config_overrides):
    config = {
        "operation": "extract",
        "api_base_url": "http://firecrawl:3002",
        "self_hosted_native_extraction_enabled": False,
        **config_overrides,
    }
    return SimpleNamespace(connector_type="firecrawl", config_json=config)


def test_self_hosted_extract_routes_to_agent_when_tool_is_available(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LODGE_FIRECRAWL_ENABLED", "true")

    capabilities = workflow_connector_execution_capabilities(
        _connector(),
        has_credentials=False,
    )

    extraction = capabilities["structured_extraction"]
    assert extraction["native_connector_available"] is False
    assert extraction["agent_tool_available"] is True
    assert extraction["recommended_execution"] == "agent_task"
    assert "build-mode agent_nodes step" in (
        native_extraction_routing_error(_connector(), has_credentials=False) or ""
    )


def test_cloud_extract_routes_to_native_connector(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LODGE_FIRECRAWL_ENABLED", "true")

    capabilities = workflow_connector_execution_capabilities(
        _connector(api_base_url="https://api.firecrawl.dev"),
        has_credentials=True,
    )

    extraction = capabilities["structured_extraction"]
    assert extraction["native_connector_available"] is True
    assert extraction["recommended_execution"] == "native_connector"
    assert native_extraction_routing_error(
        _connector(api_base_url="https://api.firecrawl.dev"),
        has_credentials=True,
    ) is None


def test_self_hosted_provider_confirmation_allows_native_connector(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LODGE_FIRECRAWL_ENABLED", "false")

    capabilities = workflow_connector_execution_capabilities(
        _connector(self_hosted_native_extraction_enabled=True),
        has_credentials=False,
    )

    assert capabilities["structured_extraction"]["recommended_execution"] == (
        "native_connector"
    )


def test_missing_native_and_agent_paths_is_a_hard_blocker(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LODGE_FIRECRAWL_ENABLED", "false")

    capabilities = workflow_connector_execution_capabilities(
        _connector(),
        has_credentials=False,
    )

    extraction = capabilities["structured_extraction"]
    assert extraction["recommended_execution"] == "blocked"
    assert "agent tool is disabled" in (
        native_extraction_routing_error(_connector(), has_credentials=False) or ""
    )
