"""Every registered connector type must survive the agent's history budget.

The agent repeatedly reported that no
HTTP connector type was registered and declared a platform blocker. It was
right that it could not see one. The catalog serialized every type's full
JSON Schema -- ~104K characters -- while `build_tool_history_content` caps a
tool result at 8K, so roughly 27 of 35 types (including `http_dataset`, the
generic HTTP/REST connector) were silently truncated away before the model
ever saw them.
"""

from __future__ import annotations

import json

import pytest

import backend.core.connectors.sources  # noqa: F401 - registers source types
from backend.core.agent.workflow_automation.connectors import (
    load_available_connector_types,
)

pytestmark = pytest.mark.unit

# Mirrors the non-document cap in backend/core/agent/loop/messages.py.
_TOOL_RESULT_CHAR_BUDGET = 8_000


def test_catalog_fits_well_inside_the_tool_result_budget() -> None:
    blob = json.dumps(load_available_connector_types())
    # Headroom matters: the catalog shares one tool result with connectors,
    # operations, graph and context assets.
    assert len(blob) < _TOOL_RESULT_CHAR_BUDGET * 0.85, len(blob)


def test_every_registered_type_is_visible_not_truncated() -> None:
    types = load_available_connector_types()
    blob = json.dumps(types)
    assert len(types) >= 30
    for entry in types:
        offset = blob.find(f'"{entry["connector_type"]}"')
        assert 0 <= offset < _TOOL_RESULT_CHAR_BUDGET, entry["connector_type"]


def test_http_dataset_is_discoverable_with_its_required_fields() -> None:
    entry = next(
        t for t in load_available_connector_types() if t["connector_type"] == "http_dataset"
    )
    assert "http" in entry["accepted_aliases"]
    assert "rest" in entry["accepted_aliases"]
    # Enough to author a payload without guessing.
    assert entry["config_required"] == [
        "dataset_url",
        "data_format",
        "output_table_name",
        "primary_key",
    ]
    assert "api_key" in entry["credential_fields"]


def test_detail_for_returns_full_schemas_for_one_type_only() -> None:
    types = load_available_connector_types("rest")  # alias of http_dataset
    detailed = [t for t in types if "config_schema" in t]

    assert len(detailed) == 1
    assert detailed[0]["connector_type"] == "http_dataset"
    assert "data_format" in detailed[0]["config_schema"]["properties"]
    assert "api_key" in detailed[0]["credentials_schema"]["properties"]
    # The rest of the catalog stays compact.
    assert all("config_schema" not in t for t in types if t is not detailed[0])


def test_unknown_detail_request_still_returns_the_compact_catalog() -> None:
    types = load_available_connector_types("not_a_real_connector")
    assert len(types) >= 30
    assert all("config_schema" not in t for t in types)


def test_stream_capable_types_are_identifiable_without_full_schemas() -> None:
    """The builder contract tells the agent to prefer a stream-capable type for
    live/tick/monitor work, so that flag has to survive compaction."""
    types = load_available_connector_types()
    streaming = {t["connector_type"] for t in types if t.get("streaming")}

    assert "hyperliquid_market_data" in streaming
    assert "coinbase_market_data" in streaming
    assert "yahoo_finance_live_market_data" in streaming
    # A polling-only source must not claim streaming.
    assert "http_dataset" not in streaming


def test_oauth_types_are_still_flagged() -> None:
    types = load_available_connector_types()
    assert any(t.get("supports_oauth") for t in types)


def test_full_schema_remains_reachable_for_any_type() -> None:
    """Compaction moved schemas behind detail_for; it must not lose them."""
    for connector_type in ("coingecko", "http_dataset"):
        entry = next(
            t
            for t in load_available_connector_types(connector_type)
            if t["connector_type"] == connector_type
        )
        assert entry["config_schema"]["properties"]
        assert "credentials_schema" in entry
        assert "documentation_url" in entry
        # Optional field names, dropped from the compact entry, come back here.
        assert isinstance(entry["config_optional"], list)


def test_types_that_need_a_person_say_so_and_give_their_fields_on_request() -> None:
    types = {t["connector_type"]: t for t in load_available_connector_types()}

    assert types["snowflake"]["needs_credentials"] is True
    assert "config_required" not in types["snowflake"]
    assert types["gmail"]["supports_oauth"] is True
    assert "needs_credentials" not in types["http_dataset"]
    # An id that does not name the product keeps its display name.
    assert types["nws"]["display_name"] == "National Weather Service"
    assert types["s3"]["output_kinds"] == ["documents", "tables"]

    detailed = next(
        t for t in load_available_connector_types("snowflake") if t["connector_type"] == "snowflake"
    )
    assert "warehouse" in detailed["config_required"]
    assert detailed["credential_fields"] == ["access_token"]
    assert detailed["display_name"] == "Snowflake"
    assert detailed["output_kinds"] == ["tables"]
