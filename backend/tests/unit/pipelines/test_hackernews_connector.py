"""Registry, config, and row helper tests for the Hacker News connector."""

from __future__ import annotations

from typing import Any

import pytest

from backend.core.connectors.sources.hackernews import (
    HackerNewsConfigError,
    HackerNewsRankingStream,
    HackerNewsSource,
    _row_from_item,
    _unix_to_iso,
)
from backend.core.connectors.sources.registry import SourceRegistry
from backend.tests.unit.pipelines.hackernews_connector_test_helpers import story

pytestmark = pytest.mark.unit

# -----------------------------------------------------------------------------
# Registry + spec
# -----------------------------------------------------------------------------


def test_hackernews_is_registered() -> None:
    assert SourceRegistry.get("hackernews") is HackerNewsSource


def test_spec_has_no_required_config_and_no_credentials() -> None:
    spec = HackerNewsSource.spec()

    assert spec.connector_type == "hackernews"
    assert spec.display_name == "Hacker News"
    assert spec.config_schema["required"] == []
    assert spec.credentials_schema.get("properties") == {}
    assert spec.supports_oauth is False


def test_spec_lists_six_ranking_streams_in_enum() -> None:
    streams_schema = HackerNewsSource.spec().config_schema["properties"]["streams"]
    enum_values = streams_schema["items"]["enum"]

    assert set(enum_values) == {
        "topstories",
        "newstories",
        "beststories",
        "askstories",
        "showstories",
        "jobstories",
    }


def test_preview_output_kinds_is_tables() -> None:
    assert HackerNewsSource.preview_output_kinds({}) == ("tables",)


def test_predict_table_names_honors_custom_output_table_name() -> None:
    assert HackerNewsSource.predict_table_names({"output_table_name": "tech_news"}) == ["tech_news"]
    assert HackerNewsSource.predict_table_names({}) == ["hackernews_items"]


# -----------------------------------------------------------------------------
# Construction / config validation
# -----------------------------------------------------------------------------


def test_construction_with_defaults_picks_all_streams() -> None:
    source = HackerNewsSource(credentials={}, config={})

    assert len(source._streams) == 6
    assert source._max_items_per_stream == 30
    assert source._output_table_name == "hackernews_items"


def test_construction_with_subset_of_streams() -> None:
    source = HackerNewsSource(
        credentials={},
        config={"streams": ["topstories", "newstories"]},
    )

    assert source._streams == ["topstories", "newstories"]
    assert len(source.streams()) == 2


def test_streams_are_normalized_and_deduplicated() -> None:
    source = HackerNewsSource(
        credentials={},
        config={"streams": ["TOPSTORIES", "  topstories  ", "newstories"]},
    )

    assert source._streams == ["topstories", "newstories"]


def test_rejects_empty_streams_list() -> None:
    with pytest.raises(HackerNewsConfigError, match="streams"):
        HackerNewsSource(credentials={}, config={"streams": []})


@pytest.mark.parametrize(
    "bad_value",
    [
        "topstories",  # str, not list
        [42],  # non-string entry
        [{"name": "topstories"}],  # not a string
    ],
)
def test_rejects_malformed_streams_list(bad_value: Any) -> None:
    with pytest.raises(HackerNewsConfigError):
        HackerNewsSource(credentials={}, config={"streams": bad_value})


def test_rejects_unknown_stream_name() -> None:
    with pytest.raises(HackerNewsConfigError, match="not one of"):
        HackerNewsSource(
            credentials={},
            config={"streams": ["topstories", "frontpage"]},
        )


@pytest.mark.parametrize("bad_value", [0, 501, True, "30", 30.0])
def test_rejects_out_of_range_max_items_per_stream(bad_value: Any) -> None:
    with pytest.raises(HackerNewsConfigError, match="max_items_per_stream"):
        HackerNewsSource(credentials={}, config={"max_items_per_stream": bad_value})


@pytest.mark.parametrize("bad_value", [0, 4, 121, True, "30"])
def test_rejects_out_of_range_request_timeout_seconds(bad_value: Any) -> None:
    with pytest.raises(HackerNewsConfigError, match="request_timeout_seconds"):
        HackerNewsSource(credentials={}, config={"request_timeout_seconds": bad_value})


def test_repr_does_not_leak_credentials() -> None:
    source = HackerNewsSource(credentials={"secret": "never-render"}, config={})

    assert "never-render" not in repr(source)


# -----------------------------------------------------------------------------
# Helpers
# -----------------------------------------------------------------------------


def test_unix_to_iso_converts_seconds_to_utc_iso() -> None:
    assert _unix_to_iso(1716000000) == "2024-05-18T02:40:00+00:00"


def test_unix_to_iso_returns_none_for_non_int() -> None:
    assert _unix_to_iso(None) is None
    assert _unix_to_iso("1716000000") is None
    assert _unix_to_iso(0) is None
    assert _unix_to_iso(-1) is None


def test_row_from_item_populates_expected_columns() -> None:
    item = story(
        item_id=42,
        title="Foo",
        score=99,
        by="bar",
        time=1716000000,
        url="https://example.com/x",
        descendants=10,
        kids=[1, 2, 3, 4],
    )

    row = _row_from_item(
        stream="topstories",
        item_id=42,
        rank=7,
        item=item,
        synced_at="2026-05-19T12:00:00+00:00",
    )

    assert row["stream"] == "topstories"
    assert row["item_id"] == 42
    assert row["rank"] == 7
    assert row["type"] == "story"
    assert row["by"] == "bar"
    assert row["time"] == 1716000000
    assert row["time_iso"] == "2024-05-18T02:40:00+00:00"
    assert row["title"] == "Foo"
    assert row["url"] == "https://example.com/x"
    assert row["score"] == 99
    assert row["descendants"] == 10
    assert row["kids_count"] == 4
    assert row["synced_at"] == "2026-05-19T12:00:00+00:00"


def test_row_from_item_handles_missing_fields_gracefully() -> None:
    # Polls and jobs may not have url or descendants
    item = {"id": 1, "type": "job", "by": "hn", "time": 1716000000, "title": "Hiring"}

    row = _row_from_item(
        stream="jobstories",
        item_id=1,
        rank=1,
        item=item,
        synced_at="2026-05-19T12:00:00+00:00",
    )

    assert row["url"] is None
    assert row["score"] is None
    assert row["descendants"] is None
    assert row["kids_count"] is None
    # HN omits dead/deleted for normal items, so missing means False.
    assert row["dead"] is False
    assert row["deleted"] is False


# -----------------------------------------------------------------------------
# Materialized source path
# -----------------------------------------------------------------------------


def test_materialized_source_path_uses_output_table_name() -> None:
    source = HackerNewsSource(credentials={}, config={"output_table_name": "front_page"})
    stream = source.streams()[0]

    assert source.materialized_source_path(stream) == "hackernews:front_page"


def test_stream_class_declares_internal_state_and_no_documents() -> None:
    assert HackerNewsRankingStream.state_mode == "internal"
    assert HackerNewsRankingStream.emit_documents is False
    assert HackerNewsRankingStream.cursor_field is None
