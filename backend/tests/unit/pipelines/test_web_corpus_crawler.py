from __future__ import annotations

from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path

import httpx
import pytest
from sqlalchemy import func
from sqlmodel import Session, col, select

from backend.models.base import utcnow
from backend.models.projects.projects import Project
from backend.models.web_corpus import (
    WebCrawlFetch,
    WebCrawlHostPolicy,
    WebCrawlLink,
    WebCrawlUrl,
)
from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.modules.web_corpus.config import CrawlConfig
from backend.modules.web_corpus.crawler import WebCrawler
from backend.modules.web_corpus.service import (
    create_corpus,
    enqueue_seed_urls,
    queued_frontier_count,
    rescore_queued_frontier,
    reset_stale_fetching_urls,
)

pytestmark = pytest.mark.unit


class _CountingStream(httpx.SyncByteStream):
    def __init__(self, chunks: list[bytes]) -> None:
        self.chunks = chunks
        self.read_count = 0

    def __iter__(self) -> Iterator[bytes]:
        for chunk in self.chunks:
            self.read_count += 1
            yield chunk


def test_enqueue_seed_urls_dedupes_canonical_urls(
    db_session: Session,
    project: Project,
) -> None:
    corpus = create_corpus(db_session, project_id=project.id, name="Sports web")

    seed_count, queued_count = enqueue_seed_urls(
        db_session,
        corpus=corpus,
        seed_urls=[
            "https://example.com/team?utm_source=x&a=1#top",
            "https://example.com/team?a=1",
        ],
    )

    assert seed_count == 1
    assert queued_count == 1
    assert queued_frontier_count(db_session, corpus.id) == 1


def test_rescore_queued_frontier_updates_existing_rows(
    db_session: Session,
    project: Project,
) -> None:
    corpus = create_corpus(db_session, project_id=project.id, name="Rescore sports web")
    db_session.add(
        WebCrawlUrl(
            tenant_id=corpus.tenant_id,
            corpus_id=corpus.id,
            project_id=corpus.project_id,
            url="https://example.test/athletics/roster",
            canonical_url="https://example.test/athletics/roster",
            url_hash="queued-roster",
            host="example.test",
            status="queued",
            priority=0,
            frontier_score=0,
        )
    )
    db_session.commit()

    count = rescore_queued_frontier(
        db_session,
        corpus=corpus,
        focus_terms=("athletics", "roster"),
    )

    assert count == 1
    frontier = db_session.scalars(
        select(WebCrawlUrl).where(WebCrawlUrl.corpus_id == corpus.id)
    ).one()
    assert frontier.frontier_score > 0
    assert frontier.priority > 0
    assert frontier.metadata_json["frontier"]["rescore"] is True


def test_reset_stale_fetching_urls_requeues_abandoned_frontier(
    db_session: Session,
    project: Project,
) -> None:
    corpus = create_corpus(db_session, project_id=project.id, name="Stale frontier web")
    stale = WebCrawlUrl(
        tenant_id=corpus.tenant_id,
        corpus_id=corpus.id,
        project_id=corpus.project_id,
        url="https://example.test/stale",
        canonical_url="https://example.test/stale",
        url_hash="stale",
        host="example.test",
        status="fetching",
        updated_at=utcnow() - timedelta(seconds=120),
    )
    fresh = WebCrawlUrl(
        tenant_id=corpus.tenant_id,
        corpus_id=corpus.id,
        project_id=corpus.project_id,
        url="https://example.test/fresh",
        canonical_url="https://example.test/fresh",
        url_hash="fresh",
        host="example.test",
        status="fetching",
        updated_at=utcnow(),
    )
    db_session.add(stale)
    db_session.add(fresh)
    db_session.commit()

    count = reset_stale_fetching_urls(db_session, corpus=corpus, older_than_seconds=60)

    assert count == 1
    rows = {
        row.url_hash: row.status
        for row in db_session.scalars(select(WebCrawlUrl).where(WebCrawlUrl.corpus_id == corpus.id))
    }
    assert rows == {"stale": "queued", "fresh": "fetching"}


def test_crawl_scheduler_skips_frontier_below_minimum_score(
    db_session: Session,
    project: Project,
    tmp_path: Path,
) -> None:
    corpus = create_corpus(db_session, project_id=project.id, name="Threshold sports web")
    db_session.add(
        WebCrawlUrl(
            tenant_id=corpus.tenant_id,
            corpus_id=corpus.id,
            project_id=corpus.project_id,
            url="https://example.test/low",
            canonical_url="https://example.test/low",
            url_hash="low-score",
            host="example.test",
            status="queued",
            priority=100,
            frontier_score=0.1,
        )
    )
    db_session.commit()

    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"unexpected fetch: {request.url}")

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        crawler = WebCrawler(
            session=db_session,
            storage=LocalFilesystemBackend(tmp_path),
            client=client,
            config=CrawlConfig(
                max_pages=1,
                min_frontier_score=0.5,
                enforce_public_network_targets=False,
            ),
        )
        result = crawler.run(corpus_id=corpus.id)

    assert result.fetched_count == 0
    assert result.failed_count == 0
    assert result.skipped_count == 0
    frontier = db_session.scalars(
        select(WebCrawlUrl).where(WebCrawlUrl.corpus_id == corpus.id)
    ).one()
    assert frontier.status == "queued"


def test_crawl_persists_raw_fetches_text_links_and_frontier(
    db_session: Session,
    project: Project,
    tmp_path: Path,
) -> None:
    corpus = create_corpus(db_session, project_id=project.id, name="Sports web")
    db_session.commit()

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nAllow: /\n")
        if request.url.path == "/":
            return httpx.Response(
                200,
                headers={"content-type": "text/html; charset=utf-8"},
                text="""
                    <html>
                      <head><title>Home</title></head>
                      <body>
                        <h1>Home page</h1>
                        <a href="/about">About</a>
                        <a href="https://other.test/transfer">External</a>
                      </body>
                    </html>
                """,
            )
        if request.url.path == "/about":
            return httpx.Response(
                200,
                headers={"content-type": "text/html; charset=utf-8"},
                text="<html><head><title>About</title></head><body>About team</body></html>",
            )
        return httpx.Response(404, text="not found")

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        crawler = WebCrawler(
            session=db_session,
            storage=LocalFilesystemBackend(tmp_path),
            client=client,
            config=CrawlConfig(
                max_pages=3,
                max_depth=None,
                enforce_public_network_targets=False,
            ),
        )
        result = crawler.run(corpus_id=corpus.id, seed_urls=["https://example.test/"])

    assert result.fetched_count == 2
    assert result.failed_count == 0
    assert result.skipped_count == 0
    assert result.discovered_count == 2

    fetches = db_session.scalars(
        select(WebCrawlFetch).where(WebCrawlFetch.corpus_id == corpus.id).order_by(WebCrawlFetch.id)
    ).all()
    assert len(fetches) == 2
    assert {fetch.title for fetch in fetches} == {"Home", "About"}
    for fetch in fetches:
        assert fetch.raw_blob_key is not None
        assert LocalFilesystemBackend(tmp_path).exists(fetch.raw_blob_key)
        assert fetch.markdown_blob_key is not None
        assert LocalFilesystemBackend(tmp_path).exists(fetch.markdown_blob_key)
        assert fetch.structured_blob_key is not None
        assert LocalFilesystemBackend(tmp_path).exists(fetch.structured_blob_key)
        assert fetch.quality_score is not None
    home_fetch = next(fetch for fetch in fetches if fetch.title == "Home")
    assert home_fetch.text_blob_key is not None
    assert b"Home page" in LocalFilesystemBackend(tmp_path).get(home_fetch.text_blob_key)
    assert b"# Home page" in LocalFilesystemBackend(tmp_path).get(home_fetch.markdown_blob_key)

    links = db_session.scalars(
        select(WebCrawlLink).where(WebCrawlLink.corpus_id == corpus.id)
    ).all()
    assert {link.normalized_to_url for link in links} == {
        "https://example.test/about",
        "https://other.test/transfer",
    }

    urls = db_session.scalars(select(WebCrawlUrl).where(WebCrawlUrl.corpus_id == corpus.id)).all()
    assert {(url.canonical_url, url.status) for url in urls} == {
        ("https://example.test/", "fetched"),
        ("https://example.test/about", "fetched"),
    }
    assert all(url.frontier_score > 0 for url in urls)


def test_robots_disallow_skips_fetch(
    db_session: Session,
    project: Project,
    tmp_path: Path,
) -> None:
    corpus = create_corpus(db_session, project_id=project.id, name="Blocked sports web")
    db_session.commit()

    requested_paths: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested_paths.append(request.url.path)
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nDisallow: /blocked\n")
        return httpx.Response(200, text="should not fetch blocked page")

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        crawler = WebCrawler(
            session=db_session,
            storage=LocalFilesystemBackend(tmp_path),
            client=client,
            config=CrawlConfig(max_pages=1, enforce_public_network_targets=False),
        )
        result = crawler.run(corpus_id=corpus.id, seed_urls=["https://example.test/blocked"])

    assert result.fetched_count == 0
    assert result.skipped_count == 1
    assert requested_paths == ["/robots.txt"]
    assert not db_session.scalars(select(WebCrawlFetch)).all()

    frontier = db_session.scalars(
        select(WebCrawlUrl).where(WebCrawlUrl.corpus_id == corpus.id)
    ).one()
    assert frontier.status == "skipped"
    assert frontier.last_error == "robots_disallow"

    policy = db_session.scalars(
        select(WebCrawlHostPolicy).where(
            WebCrawlHostPolicy.corpus_id == corpus.id,
            col(WebCrawlHostPolicy.host) == "example.test",
        )
    ).one()
    assert policy.robots_blob_key is not None


def test_invalid_fetch_url_failure_does_not_abort_run(
    db_session: Session,
    project: Project,
    tmp_path: Path,
) -> None:
    corpus = create_corpus(db_session, project_id=project.id, name="Bad redirect sports web")
    db_session.commit()

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"location": "https:Call-Us"})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        crawler = WebCrawler(
            session=db_session,
            storage=LocalFilesystemBackend(tmp_path),
            client=client,
            config=CrawlConfig(
                max_pages=1,
                respect_robots=False,
                enforce_public_network_targets=False,
            ),
        )
        result = crawler.run(corpus_id=corpus.id, seed_urls=["https://example.test/bad"])

    assert result.fetched_count == 0
    assert result.failed_count == 1

    frontier = db_session.scalars(
        select(WebCrawlUrl).where(WebCrawlUrl.corpus_id == corpus.id)
    ).one()
    assert frontier.status == "failed"
    assert frontier.last_error == "For absolute URLs, path must be empty or begin with '/'"

    fetch = db_session.scalars(
        select(WebCrawlFetch).where(WebCrawlFetch.corpus_id == corpus.id)
    ).one()
    assert fetch.status == "failed"
    assert fetch.reason == "InvalidURL"
    assert fetch.error_text == "For absolute URLs, path must be empty or begin with '/'"


def test_response_size_cap_stops_streaming_body(
    db_session: Session,
    project: Project,
    tmp_path: Path,
) -> None:
    corpus = create_corpus(db_session, project_id=project.id, name="Large sports web")
    db_session.commit()
    body = _CountingStream([b"1" * 512, b"2" * 512, b"3", b"should-not-read"])

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-type": "text/html; charset=utf-8"},
            stream=body,
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        crawler = WebCrawler(
            session=db_session,
            storage=LocalFilesystemBackend(tmp_path),
            client=client,
            config=CrawlConfig(
                max_pages=1,
                max_response_bytes=1024,
                respect_robots=False,
                enforce_public_network_targets=False,
            ),
        )
        result = crawler.run(corpus_id=corpus.id, seed_urls=["https://example.test/large"])

    assert result.fetched_count == 0
    assert result.failed_count == 1
    assert body.read_count == 3

    fetch = db_session.scalars(
        select(WebCrawlFetch).where(WebCrawlFetch.corpus_id == corpus.id)
    ).one()
    assert fetch.status == "failed"
    assert fetch.reason == "response_too_large"
    assert fetch.content_length == 0
    assert fetch.raw_blob_key is None
    assert fetch.error_text == "response exceeded max_response_bytes (1025 > 1024)"


def test_response_size_cap_uses_content_length_without_reading_body(
    db_session: Session,
    project: Project,
    tmp_path: Path,
) -> None:
    corpus = create_corpus(db_session, project_id=project.id, name="Large declared sports web")
    db_session.commit()
    body = _CountingStream([b"should-not-read"])

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={
                "content-length": "1025",
                "content-type": "text/html; charset=utf-8",
            },
            stream=body,
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        crawler = WebCrawler(
            session=db_session,
            storage=LocalFilesystemBackend(tmp_path),
            client=client,
            config=CrawlConfig(
                max_pages=1,
                max_response_bytes=1024,
                respect_robots=False,
                enforce_public_network_targets=False,
            ),
        )
        result = crawler.run(corpus_id=corpus.id, seed_urls=["https://example.test/large"])

    assert result.failed_count == 1
    assert body.read_count == 0

    fetch = db_session.scalars(
        select(WebCrawlFetch).where(WebCrawlFetch.corpus_id == corpus.id)
    ).one()
    assert fetch.reason == "response_too_large"
    assert fetch.error_text == "response exceeded max_response_bytes (1025 > 1024)"


def test_frontier_scans_past_host_delayed_batch(
    db_session: Session,
    project: Project,
    tmp_path: Path,
) -> None:
    corpus = create_corpus(db_session, project_id=project.id, name="Polite sports web")
    future = utcnow() + timedelta(hours=1)
    db_session.add(
        WebCrawlHostPolicy(
            tenant_id=corpus.tenant_id,
            corpus_id=corpus.id,
            project_id=corpus.project_id,
            host="blocked.test",
            next_fetch_after=future,
        )
    )
    for index in range(100):
        db_session.add(
            WebCrawlUrl(
                tenant_id=corpus.tenant_id,
                corpus_id=corpus.id,
                project_id=corpus.project_id,
                url=f"https://blocked.test/{index}",
                canonical_url=f"https://blocked.test/{index}",
                url_hash=f"blocked-{index}",
                host="blocked.test",
                status="queued",
                priority=100,
            )
        )
    db_session.add(
        WebCrawlUrl(
            tenant_id=corpus.tenant_id,
            corpus_id=corpus.id,
            project_id=corpus.project_id,
            url="https://ready.test/",
            canonical_url="https://ready.test/",
            url_hash="ready",
            host="ready.test",
            status="queued",
            priority=1,
        )
    )
    db_session.commit()

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "ready.test"
        return httpx.Response(
            200,
            headers={"content-type": "text/html; charset=utf-8"},
            text="<html><body>ready</body></html>",
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        crawler = WebCrawler(
            session=db_session,
            storage=LocalFilesystemBackend(tmp_path),
            client=client,
            config=CrawlConfig(
                max_pages=1,
                respect_robots=False,
                enforce_public_network_targets=False,
            ),
        )
        result = crawler.run(corpus_id=corpus.id)

    assert result.fetched_count == 1
    ready = db_session.scalars(
        select(WebCrawlUrl).where(
            WebCrawlUrl.corpus_id == corpus.id,
            WebCrawlUrl.host == "ready.test",
        )
    ).one()
    assert ready.status == "fetched"
    delayed_count = db_session.scalar(
        select(func.count())
        .select_from(WebCrawlUrl)
        .where(WebCrawlUrl.corpus_id == corpus.id, WebCrawlUrl.host == "blocked.test")
        .where(col(WebCrawlUrl.next_fetch_after).is_not(None))
    )
    assert delayed_count == 0
