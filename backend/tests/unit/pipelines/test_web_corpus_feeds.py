from __future__ import annotations

from pathlib import Path

import httpx
import pytest
from sqlmodel import Session, select

from backend.models.projects.projects import Project
from backend.models.web_corpus import WebCorpusSeed, WebCrawlLink, WebCrawlUrl
from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.modules.web_corpus.config import CrawlConfig
from backend.modules.web_corpus.crawler import WebCrawler
from backend.modules.web_corpus.extract import MAX_ANCHOR_TEXT_CHARS
from backend.modules.web_corpus.fetch_content import extract_response_text
from backend.modules.web_corpus.service import create_corpus
from backend.modules.web_corpus.url import canonicalize_url

pytestmark = pytest.mark.unit


def test_extract_response_text_parses_rss_feed_entries() -> None:
    page = extract_response_text(
        b"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0">
  <channel>
    <title>Research Updates</title>
    <link>https://example.test/</link>
    <description>Latest public updates</description>
    <item>
      <guid>entry-1</guid>
      <title>First dataset release</title>
      <link>https://example.test/posts/first-dataset</link>
      <description><![CDATA[<p>Public dataset summary.</p>]]></description>
    </item>
  </channel>
</rss>""",
        "application/rss+xml; charset=utf-8",
    )

    assert page is not None
    assert page.title == "Research Updates"
    assert page.links[0].href == "https://example.test/posts/first-dataset"
    assert page.links[0].rel == "feed-entry"
    assert "First dataset release" in page.markdown
    assert page.structured_elements[0].metadata["source"] == "web_feed"


def test_extract_response_text_parses_json_feed_entries() -> None:
    page = extract_response_text(
        b"""{
  "version": "https://jsonfeed.org/version/1.1",
  "title": "JSON research feed",
  "items": [
    {
      "id": "json-1",
      "url": "https://example.test/reports/json-1",
      "title": "JSON feed report",
      "content_text": "A structured report from a JSON Feed source."
    }
  ]
}""",
        "application/feed+json",
    )

    assert page is not None
    assert page.title == "JSON research feed"
    assert page.links[0].href == "https://example.test/reports/json-1"
    assert "A structured report" in page.text


def test_extract_response_text_parses_sitemap_links() -> None:
    page = extract_response_text(
        b"""<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
  <url><loc>https://example.test/a</loc></url>
  <url><loc>https://example.test/b</loc></url>
</urlset>""",
        "application/xml",
    )

    assert page is not None
    assert page.title == "Sitemap"
    assert [link.href for link in page.links] == [
        "https://example.test/a",
        "https://example.test/b",
    ]
    assert page.links[0].rel == "sitemap-url"
    assert page.structured_elements[0].metadata["source"] == "web_sitemap"


def test_extract_response_text_clamps_long_sitemap_anchor_text() -> None:
    long_path = "a" * 600
    page = extract_response_text(
        f"""<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
  <url><loc>https://example.test/{long_path}</loc></url>
</urlset>""".encode(),
        "application/xml",
    )

    assert page is not None
    assert page.links[0].href == f"https://example.test/{long_path}"
    assert page.links[0].anchor_text is not None
    assert len(page.links[0].anchor_text) == MAX_ANCHOR_TEXT_CHARS


def test_crawler_discovers_feed_entry_links(
    db_session: Session,
    project: Project,
    tmp_path: Path,
) -> None:
    corpus = create_corpus(db_session, project_id=project.id, name="Feed discovery corpus")
    db_session.commit()

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/feed.xml":
            return httpx.Response(
                200,
                headers={"content-type": "application/rss+xml; charset=utf-8"},
                text="""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0">
  <channel>
    <title>Discovery Feed</title>
    <link>https://example.test/</link>
    <item>
      <title>Scouting report</title>
      <link>https://example.test/reports/scouting</link>
    </item>
  </channel>
</rss>""",
            )
        return httpx.Response(404, text="not found")

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        result = WebCrawler(
            session=db_session,
            storage=LocalFilesystemBackend(tmp_path),
            client=client,
            config=CrawlConfig(
                max_pages=1,
                respect_robots=False,
                enforce_public_network_targets=False,
            ),
        ).run(corpus_id=corpus.id, seed_urls=["https://example.test/feed.xml"])

    story = canonicalize_url("https://example.test/reports/scouting")
    queued = db_session.scalars(
        select(WebCrawlUrl)
        .where(WebCrawlUrl.corpus_id == corpus.id)
        .where(WebCrawlUrl.url_hash == story.url_hash)
    ).one()
    link = db_session.scalars(
        select(WebCrawlLink)
        .where(WebCrawlLink.corpus_id == corpus.id)
        .where(WebCrawlLink.to_url_hash == story.url_hash)
    ).one()
    assert result.fetched_count == 1
    assert result.discovered_count == 1
    assert queued.status == "queued"
    assert queued.depth == 1
    assert link.link_kind == "feed_entry"


def test_crawler_enqueues_robots_sitemap(
    db_session: Session,
    project: Project,
    tmp_path: Path,
) -> None:
    corpus = create_corpus(db_session, project_id=project.id, name="Robots sitemap corpus")
    db_session.commit()

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(
                200,
                text=("User-agent: *\nAllow: /\nSitemap: https://example.test/sitemap.xml\n"),
            )
        if request.url.path == "/start":
            return httpx.Response(
                200,
                headers={"content-type": "text/html; charset=utf-8"},
                text="<html><body><h1>Start</h1></body></html>",
            )
        return httpx.Response(404, text="not found")

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        result = WebCrawler(
            session=db_session,
            storage=LocalFilesystemBackend(tmp_path),
            client=client,
            config=CrawlConfig(max_pages=1, enforce_public_network_targets=False),
        ).run(corpus_id=corpus.id, seed_urls=["https://example.test/start"])

    sitemap = canonicalize_url("https://example.test/sitemap.xml")
    queued = db_session.scalars(
        select(WebCrawlUrl)
        .where(WebCrawlUrl.corpus_id == corpus.id)
        .where(WebCrawlUrl.url_hash == sitemap.url_hash)
    ).one()
    seed = db_session.scalars(
        select(WebCorpusSeed)
        .where(WebCorpusSeed.corpus_id == corpus.id)
        .where(WebCorpusSeed.seed_url_hash == sitemap.url_hash)
    ).one()
    assert result.fetched_count == 1
    assert queued.status == "queued"
    assert seed.seed_kind == "robots_sitemap"
