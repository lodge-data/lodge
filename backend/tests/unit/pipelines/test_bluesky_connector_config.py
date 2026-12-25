"""Tests for Bluesky connector registration, spec, and config validation."""

from __future__ import annotations

from typing import Any

import pytest

from backend.core.connectors.sources.bluesky import (
    BlueskyConfigError,
    BlueskySource,
    _is_valid_handle,
)
from backend.core.connectors.sources.registry import SourceRegistry
from backend.tests.unit.pipelines.bluesky_connector_test_helpers import config

pytestmark = pytest.mark.unit


def test_bluesky_is_registered() -> None:
    assert SourceRegistry.get("bluesky") is BlueskySource


def test_spec_requires_handles_and_has_no_credentials() -> None:
    spec = BlueskySource.spec()

    assert spec.connector_type == "bluesky"
    assert spec.config_schema["required"] == ["handles"]
    assert spec.credentials_schema["properties"]["publishing_token"]["x-lodge-secret"]
    assert not spec.credentials_schema.get("required")


def test_preview_output_kinds_is_tables() -> None:
    assert BlueskySource.preview_output_kinds({}) == ("tables",)


def test_predict_table_names_honors_custom_output_table_name() -> None:
    assert BlueskySource.predict_table_names({"output_table_name": "my_feed"}) == ["my_feed"]
    assert BlueskySource.predict_table_names({}) == ["bluesky_posts"]


@pytest.mark.parametrize(
    "handle",
    ["bsky.app", "jay.bsky.team", "example.com", "a.b.c"],
)
def test_valid_handle_accepted(handle: str) -> None:
    assert _is_valid_handle(handle) is True


@pytest.mark.parametrize(
    "handle",
    ["", "ab", "no-dot", "Foo.Bar", ".bsky.app", "bsky..app", "bsky.app.", "bsky app"],
)
def test_invalid_handle_rejected(handle: str) -> None:
    assert _is_valid_handle(handle) is False


def test_construction_strips_at_prefix_and_lowercases() -> None:
    source = BlueskySource(credentials={}, config={"handles": ["@Bsky.App", "Jay.bsky.Team"]})

    assert source._handles == ["bsky.app", "jay.bsky.team"]


def test_construction_dedupes_handles() -> None:
    source = BlueskySource(
        credentials={},
        config={"handles": ["bsky.app", "BSKY.APP", "  bsky.app  "]},
    )

    assert source._handles == ["bsky.app"]


@pytest.mark.parametrize("bad", [None, [], "bsky.app", [42], [{"h": "bsky.app"}]])
def test_rejects_malformed_handles_field(bad: Any) -> None:
    with pytest.raises(BlueskyConfigError):
        BlueskySource(credentials={}, config={"handles": bad})


def test_rejects_invalid_handle_format() -> None:
    with pytest.raises(BlueskyConfigError, match="not a valid handle"):
        BlueskySource(credentials={}, config={"handles": ["nodot"]})


def test_rejects_too_many_handles() -> None:
    with pytest.raises(BlueskyConfigError, match="max"):
        BlueskySource(
            credentials={},
            config={"handles": [f"h{i}.bsky.test" for i in range(60)]},
        )


@pytest.mark.parametrize("bad", [0, 1001, True, "100"])
def test_rejects_out_of_range_max_posts(bad: Any) -> None:
    with pytest.raises(BlueskyConfigError, match="max_posts_per_handle_per_sync"):
        BlueskySource(credentials={}, config=config(max_posts_per_handle_per_sync=bad))


@pytest.mark.parametrize("bad", [0, 3651, True, "30"])
def test_rejects_out_of_range_initial_lookback(bad: Any) -> None:
    with pytest.raises(BlueskyConfigError, match="initial_lookback_days"):
        BlueskySource(credentials={}, config=config(initial_lookback_days=bad))


def test_repr_does_not_leak_credentials() -> None:
    source = BlueskySource(credentials={"secret": "never-render"}, config=config())

    assert "never-render" not in repr(source)
