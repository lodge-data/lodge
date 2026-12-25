"""Tests for the rss_atom connector source."""

# ruff: noqa: F403,F405

from __future__ import annotations

from backend.tests.unit.pipelines.rss_atom_connector_helpers import *  # noqa: F403


def test_rss_atom_is_registered_under_rss_atom_type() -> None:
    assert SourceRegistry.get("rss_atom") is RSSAtomSource


def test_spec_declares_required_seed_mode_and_no_credentials() -> None:
    spec = RSSAtomSource.spec()

    assert spec.connector_type == "rss_atom"
    assert spec.display_name == "RSS / Atom"
    assert spec.config_schema["required"] == ["seed_mode"]
    assert spec.credentials_schema.get("properties") == {}
    assert spec.supports_oauth is False


def test_spec_marks_supports_incremental_and_internal_state() -> None:
    spec = RSSAtomSource.spec()

    assert spec.features["supports_incremental"] is True
    assert spec.features["default_state_mode"] == "internal"


def test_spec_lists_every_expected_config_field() -> None:
    props = RSSAtomSource.spec().config_schema["properties"]

    expected = {
        "seed_mode",
        "feed_urls",
        "seed_datatable_id",
        "seed_url_column",
        "output_table_name",
        "user_agent",
        "request_timeout_seconds",
        "max_entries_per_feed_per_sync",
        "initial_lookback_days",
    }
    assert set(props.keys()) == expected


def test_preview_output_kinds_is_tables_regardless_of_config() -> None:
    assert RSSAtomSource.preview_output_kinds({}) == ("tables",)
    assert RSSAtomSource.preview_output_kinds({"seed_mode": "list"}) == ("tables",)


def test_predict_table_names_honors_custom_output_table_name() -> None:
    assert RSSAtomSource.predict_table_names({"output_table_name": "blog_posts"}) == ["blog_posts"]
    assert RSSAtomSource.predict_table_names({}) == ["rss_entries"]


# -----------------------------------------------------------------------------
# Construction / config validation
# -----------------------------------------------------------------------------


def test_construction_with_urls_mode_succeeds() -> None:
    source = RSSAtomSource(credentials={}, config=_config())

    assert source._seed_mode == "list"
    assert source._configured_feed_urls == ["https://example.com/feed.xml"]
    assert source._output_table_name == "rss_entries"


def test_construction_with_datatable_mode_succeeds() -> None:
    table_id = uuid.uuid4()
    source = RSSAtomSource(
        credentials={},
        config={
            "seed_mode": "datatable",
            "seed_datatable_id": str(table_id),
            "seed_url_column": "url",
        },
    )

    assert source._seed_mode == "datatable"
    assert source._seed_datatable_id == table_id
    assert source._seed_url_column == "url"


@pytest.mark.parametrize("seed_mode", ["", "URLS", "Urls", "rss", None, 1])
def test_rejects_unknown_seed_mode(seed_mode: Any) -> None:
    with pytest.raises(RSSAtomConfigError, match="seed_mode"):
        RSSAtomSource(credentials={}, config={"seed_mode": seed_mode})


def test_rejects_empty_feed_urls_when_seed_mode_is_list() -> None:
    with pytest.raises(RSSAtomConfigError, match="feed_urls"):
        RSSAtomSource(credentials={}, config={"seed_mode": "list", "feed_urls": []})


@pytest.mark.parametrize(
    "bad_urls",
    [
        "https://example.com/feed.xml",  # str, not list
        ["ftp://example.com/feed"],  # bad scheme
        ["https://example.com/feed", 42],  # non-string entry
        [{"url": "https://example.com"}],  # not a string
    ],
)
def test_rejects_malformed_feed_urls(bad_urls: Any) -> None:
    with pytest.raises(RSSAtomConfigError):
        RSSAtomSource(credentials={}, config={"seed_mode": "list", "feed_urls": bad_urls})


def test_rejects_missing_seed_datatable_id_when_seed_mode_is_datatable() -> None:
    with pytest.raises(RSSAtomConfigError, match="seed_datatable_id"):
        RSSAtomSource(
            credentials={},
            config={"seed_mode": "datatable", "seed_url_column": "url"},
        )


def test_rejects_invalid_uuid_for_seed_datatable_id() -> None:
    with pytest.raises(RSSAtomConfigError, match="UUID"):
        RSSAtomSource(
            credentials={},
            config={
                "seed_mode": "datatable",
                "seed_datatable_id": "not-a-uuid",
                "seed_url_column": "url",
            },
        )


def test_rejects_empty_seed_url_column_when_seed_mode_is_datatable() -> None:
    with pytest.raises(RSSAtomConfigError, match="seed_url_column"):
        RSSAtomSource(
            credentials={},
            config={
                "seed_mode": "datatable",
                "seed_datatable_id": str(uuid.uuid4()),
                "seed_url_column": "",
            },
        )


@pytest.mark.parametrize("bad_timeout", [0, 4, 121, True, "30", 30.0])
def test_rejects_out_of_range_request_timeout(bad_timeout: Any) -> None:
    with pytest.raises(RSSAtomConfigError, match="request_timeout_seconds"):
        RSSAtomSource(credentials={}, config=_config(request_timeout_seconds=bad_timeout))


@pytest.mark.parametrize("bad_value", [0, 2001, True, "200", 200.0])
def test_rejects_out_of_range_max_entries_per_feed(bad_value: Any) -> None:
    with pytest.raises(RSSAtomConfigError, match="max_entries_per_feed_per_sync"):
        RSSAtomSource(
            credentials={},
            config=_config(max_entries_per_feed_per_sync=bad_value),
        )


@pytest.mark.parametrize("bad_value", [0, 3651, True, "30", 30.0])
def test_rejects_out_of_range_initial_lookback_days(bad_value: Any) -> None:
    with pytest.raises(RSSAtomConfigError, match="initial_lookback_days"):
        RSSAtomSource(credentials={}, config=_config(initial_lookback_days=bad_value))


def test_repr_does_not_leak_user_agent_or_credentials() -> None:
    source = RSSAtomSource(credentials={"secret": "should-never-render"}, config=_config())

    text = repr(source)
    assert "should-never-render" not in text
    assert "rss_atom" not in text  # repr is type-prefixed, not connector_type-typed


# -----------------------------------------------------------------------------
# check_connection
# -----------------------------------------------------------------------------
