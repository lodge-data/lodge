"""Tests for the rss_atom connector source."""

# ruff: noqa: F403,F405

from __future__ import annotations

from backend.tests.unit.pipelines.rss_atom_connector_helpers import *  # noqa: F403


def test_categorize_error_maps_config_error_to_config_invalid() -> None:
    error = RSSAtomSource.categorize_error(RSSAtomConfigError("bad seed_mode"))

    assert error.kind == "config_invalid"
    assert error.is_terminal is True


def test_categorize_error_maps_httpx_errors_to_network() -> None:
    error = RSSAtomSource.categorize_error(httpx.ConnectError("dns lookup failed"))

    assert error.kind == "network"
    assert error.is_terminal is False


def test_categorize_error_maps_connection_error_to_network() -> None:
    error = RSSAtomSource.categorize_error(ConnectionError("refused"))

    assert error.kind == "network"


def test_categorize_error_falls_back_to_unknown() -> None:
    error = RSSAtomSource.categorize_error(ValueError("something else"))

    assert error.kind == "unknown"


def test_categorize_error_redacts_credential_shaped_substrings() -> None:
    exc = ValueError("Bearer sk_test_thisisfake12345abcdef should never appear")
    error = RSSAtomSource.categorize_error(exc)

    assert "sk_test_thisisfake12345abcdef" not in error.message
    assert "REDACTED" in error.message


# -----------------------------------------------------------------------------
# Materialized source path
# -----------------------------------------------------------------------------


def test_materialized_source_path_uses_output_table_name() -> None:
    source = RSSAtomSource(credentials={}, config=_config(output_table_name="my_blog_feed"))
    stream = source.streams()[0]

    assert source.materialized_source_path(stream) == "rss_atom:my_blog_feed"


def test_module_exports_registered_source_class() -> None:
    """``rss_atom`` must be importable as a module so the package
    __init__ side-effect can register the source class on import.
    """

    assert rss_atom_module.RSSAtomSource.connector_type == "rss_atom"
    assert RSSAtomEntriesStream.state_mode == "internal"
    assert RSSAtomEntriesStream.emit_documents is False


# -----------------------------------------------------------------------------
# SSRF guard
# -----------------------------------------------------------------------------


def _fixed_resolver(ip: str):
    def _r(_: str) -> list[str]:
        return [ip]

    return _r


def test_safe_feed_url_accepts_public_ip() -> None:
    ok, reason = _is_safe_feed_url(
        "https://example.com/feed",
        resolver=_fixed_resolver("93.184.216.34"),
    )
    assert ok is True
    assert reason is None


@pytest.mark.parametrize(
    "ip",
    [
        "169.254.169.254",  # AWS / GCP IMDS link-local
        "127.0.0.1",  # loopback
        "10.0.0.1",  # RFC1918
        "192.168.1.1",  # RFC1918
        "172.16.0.5",  # RFC1918
        "0.0.0.0",  # unspecified
        "::1",  # IPv6 loopback
        "fe80::1",  # IPv6 link-local
        "fc00::1",  # IPv6 unique local
    ],
)
def test_safe_feed_url_rejects_private_or_metadata_addresses(ip: str) -> None:
    ok, reason = _is_safe_feed_url(
        "https://attacker.example.com/feed",
        resolver=_fixed_resolver(ip),
    )
    assert ok is False
    assert reason is not None and "non-public" in reason


@pytest.mark.parametrize(
    "url",
    [
        "ftp://example.com/feed",
        "file:///etc/passwd",
        "javascript:alert(1)",
        "gopher://example.com/feed",
    ],
)
def test_safe_feed_url_rejects_non_http_schemes(url: str) -> None:
    ok, reason = _is_safe_feed_url(url, resolver=_fixed_resolver("93.184.216.34"))
    assert ok is False
    assert reason is not None and "scheme" in reason


def test_safe_feed_url_rejects_metadata_hostname_before_dns() -> None:
    def _explode(_: str) -> list[str]:
        raise AssertionError("metadata host must be rejected before DNS")

    ok, reason = _is_safe_feed_url(
        "http://metadata.google.internal/computeMetadata/v1/",
        resolver=_explode,
    )
    assert ok is False
    assert reason is not None and "metadata" in reason


def test_safe_feed_url_rejects_unparseable_input() -> None:
    ok, reason = _is_safe_feed_url("https://", resolver=_fixed_resolver("93.184.216.34"))
    assert ok is False
    assert reason is not None


def test_safe_feed_url_propagates_dns_failure() -> None:
    def _fail(_: str) -> list[str]:
        raise OSError("nodename nor servname provided")

    ok, reason = _is_safe_feed_url(
        "https://does-not-exist.example.com/feed",
        resolver=_fail,
    )
    assert ok is False
    assert reason is not None and "dns" in reason


def test_strip_url_credentials_removes_userinfo() -> None:
    assert (
        _strip_url_credentials("https://user:pass@example.com/feed?x=1")
        == "https://example.com/feed?x=1"
    )


def test_strip_url_credentials_preserves_clean_url() -> None:
    assert (
        _strip_url_credentials("https://example.com:8080/feed") == "https://example.com:8080/feed"
    )


def test_check_connection_refuses_ssrf_target(monkeypatch: pytest.MonkeyPatch) -> None:
    source = RSSAtomSource(
        credentials={},
        config=_config(feed_urls=["http://169.254.169.254/latest/meta-data/"]),
    )

    def _attacker_resolves_to_link_local(host: str, *args: Any, **kwargs: Any) -> list[Any]:
        return [(socket.AF_INET, 0, 0, "", ("169.254.169.254", 0))]

    monkeypatch.setattr(socket, "getaddrinfo", _attacker_resolves_to_link_local)

    ok, reason = source.check_connection()
    assert ok is False
    assert reason is not None and ("non-public" in reason or "metadata" in reason)


def test_stream_skips_ssrf_target_silently(monkeypatch: pytest.MonkeyPatch) -> None:
    """A feed URL that resolves to a private address must be skipped,
    not crash the whole sync. Mirrors the per-feed error policy.
    """

    bad_url = "http://attacker.example.com/feed"
    good_url = "https://example.com/feed.xml"

    def _resolver(host: str, *args: Any, **kwargs: Any) -> list[Any]:
        if "attacker" in host:
            return [(socket.AF_INET, 0, 0, "", ("10.0.0.1", 0))]
        return [(socket.AF_INET, 0, 0, "", ("93.184.216.34", 0))]

    monkeypatch.setattr(socket, "getaddrinfo", _resolver)

    feed_body = _atom_feed(_atom_entry())
    _patch_async_client(monkeypatch, {good_url: feed_body, bad_url: feed_body})

    source = RSSAtomSource(credentials={}, config=_config(feed_urls=[bad_url, good_url]))
    stream = source.streams()[0]
    records = _async_collect(stream.read_records(SyncMode.INCREMENTAL, stream_state=None))

    feed_urls = {r.data["feed_url"] for r in records}
    assert feed_urls == {good_url}, "SSRF target must not contribute any rows"
