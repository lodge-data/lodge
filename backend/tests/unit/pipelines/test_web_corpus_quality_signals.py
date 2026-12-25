from __future__ import annotations

import pytest

from backend.modules.web_corpus.extract import ExtractedLink
from backend.modules.web_corpus.quality import score_url_candidate
from backend.modules.web_corpus.url import canonicalize_url

pytestmark = pytest.mark.unit


def test_publisher_license_queries_are_canonicalized_away() -> None:
    clean = canonicalize_url(
        "https://www.example.com/story/sports/college/football/2026/05/30/story-id/90337730007/"
    )
    gated = canonicalize_url(
        "https://www.example.com/story/sports/college/football/2026/05/30/story-id/90337730007/"
        "?gca-cat=p&gnt-cfr=1&gnt-djm=1&utm_source=x"
    )

    assert gated.url == clean.url
    assert gated.url_hash == clean.url_hash


def test_listing_archive_and_sitemap_variants_score_below_frontier_threshold() -> None:
    category_page = score_url_candidate(
        source=None,
        target=canonicalize_url("https://example.test/category/nil/page/2/"),
        link=ExtractedLink(href="https://example.test/category/nil/page/2/"),
        focus_terms=("nil", "college sports"),
    )
    query_page = score_url_candidate(
        source=None,
        target=canonicalize_url("https://example.test/college-sports?p=4"),
        link=ExtractedLink(href="https://example.test/college-sports?p=4"),
        focus_terms=("college sports",),
    )
    sitemap = score_url_candidate(
        source=None,
        target=canonicalize_url("https://example.test/sitemaps/google_news"),
        link=ExtractedLink(href="https://example.test/sitemaps/google_news"),
        focus_terms=("college sports",),
    )

    assert category_page.score < 0.35
    assert "listing_or_archive_url" in category_page.reasons
    assert query_page.score < 0.35
    assert "listing_or_archive_url" in query_page.reasons
    assert sitemap.score < 0.35
    assert "listing_or_archive_url" in sitemap.reasons


def test_embedded_email_and_browser_artifact_paths_score_below_frontier_threshold() -> None:
    embedded_email = score_url_candidate(
        source=None,
        target=canonicalize_url(
            "https://example.test/2026/05/recruiting-roundup/editor@example.edu"
        ),
        link=ExtractedLink(href="https://example.test/2026/05/recruiting-roundup/editor@example.edu"),
        focus_terms=("recruiting",),
    )
    browser_artifact = score_url_candidate(
        source=None,
        target=canonicalize_url(
            'https://example.test/news/college-sports-eligibility.aspx%22%20/t%20%22_blank'
        ),
        link=ExtractedLink(href="https://example.test/news/college-sports-eligibility.aspx"),
        focus_terms=("college sports",),
    )

    assert embedded_email.score < 0.35
    assert "malformed_embedded_target" in embedded_email.reasons
    assert browser_artifact.score < 0.35
    assert "malformed_embedded_target" in browser_artifact.reasons


def test_wayback_capture_lists_score_below_frontier_threshold_but_captures_remain() -> None:
    capture_list = score_url_candidate(
        source=None,
        target=canonicalize_url(
            "https://web.archive.org/web/20240912150908*/https://example.test/nil-policy.aspx"
        ),
        link=ExtractedLink(
            href="https://web.archive.org/web/20240912150908*/https://example.test/nil-policy.aspx"
        ),
        focus_terms=("nil", "college sports"),
    )
    screenshot = score_url_candidate(
        source=None,
        target=canonicalize_url(
            "https://web.archive.org/web/20240912150908/http://web.archive.org/screenshot/"
            "https://example.test/nil-policy.aspx"
        ),
        link=ExtractedLink(href="https://web.archive.org/screenshot/https://example.test/nil-policy.aspx"),
        focus_terms=("nil", "college sports"),
    )
    archived_page = score_url_candidate(
        source=None,
        target=canonicalize_url(
            "https://web.archive.org/web/20240912150908/https://example.test/nil-policy.aspx"
        ),
        link=ExtractedLink(
            href="https://web.archive.org/web/20240912150908/https://example.test/nil-policy.aspx"
        ),
        focus_terms=("nil", "college sports"),
    )

    assert capture_list.score < 0.35
    assert "archive_capture_listing" in capture_list.reasons
    assert screenshot.score < 0.35
    assert "archive_capture_listing" in screenshot.reasons
    assert "archive_capture_listing" not in archived_page.reasons
