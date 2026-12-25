from __future__ import annotations

import pytest

from backend.modules.web_corpus.url import UrlRejected, canonicalize_url, robots_url_for

pytestmark = pytest.mark.unit


def test_canonicalize_url_normalizes_for_frontier_deduplication() -> None:
    canonical = canonicalize_url(
        "HTTPS://Example.COM:443/a%20space/?utm_source=news&b=2&a=1#section"
    )

    assert canonical.url == "https://example.com/a%20space/?a=1&b=2"
    assert canonical.host == "example.com"
    assert len(canonical.url_hash) == 64


def test_canonicalize_url_resolves_relative_links() -> None:
    canonical = canonicalize_url("../about?fbclid=drop&tab=team", base_url="https://x.test/a/b/")

    assert canonical.url == "https://x.test/a/about?tab=team"


@pytest.mark.parametrize(
    "raw_url",
    [
        "mailto:coach@example.com",
        "https://user:password@example.com/private",
        "https://example.com:bad/",
        "http://[::1",
    ],
)
def test_canonicalize_url_rejects_urls_that_should_not_enter_frontier(raw_url: str) -> None:
    with pytest.raises(UrlRejected):
        canonicalize_url(raw_url)


def test_canonicalize_url_rejects_urls_too_large_for_frontier_schema() -> None:
    with pytest.raises(UrlRejected, match="URL exceeds"):
        canonicalize_url(f"https://example.com/{'a' * 4096}")


def test_robots_url_for_uses_origin_root() -> None:
    canonical = canonicalize_url("https://example.com:8443/sports/team?a=1")

    assert robots_url_for(canonical) == "https://example.com:8443/robots.txt"
