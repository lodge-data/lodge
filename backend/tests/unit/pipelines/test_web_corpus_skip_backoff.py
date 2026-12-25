from __future__ import annotations

from pathlib import Path

import httpx
import pytest
from sqlmodel import Session, col, select

from backend.models.projects.projects import Project
from backend.models.web_corpus import WebCrawlHostPolicy, WebCrawlUrl
from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.modules.web_corpus.config import CrawlConfig
from backend.modules.web_corpus.crawler import WebCrawler
from backend.modules.web_corpus.service import create_corpus

pytestmark = pytest.mark.unit


def test_repeated_robots_skips_back_off_host_before_budget_is_burned(
    db_session: Session,
    project: Project,
    tmp_path: Path,
) -> None:
    corpus = create_corpus(db_session, project_id=project.id, name="Blocked host sports web")
    db_session.commit()

    requested_paths: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested_paths.append(request.url.path)
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nDisallow: /blocked\n")
        raise AssertionError(f"unexpected fetch: {request.url}")

    seed_urls = [f"https://example.test/blocked/{index}" for index in range(4)]
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        crawler = WebCrawler(
            session=db_session,
            storage=LocalFilesystemBackend(tmp_path),
            client=client,
            config=CrawlConfig(
                max_pages=4,
                enforce_public_network_targets=False,
                host_error_backoff_threshold=2,
            ),
        )
        result = crawler.run(corpus_id=corpus.id, seed_urls=seed_urls)

    assert result.fetched_count == 0
    assert result.skipped_count == 2
    assert requested_paths == ["/robots.txt"]

    policy = db_session.scalars(
        select(WebCrawlHostPolicy).where(
            WebCrawlHostPolicy.corpus_id == corpus.id,
            col(WebCrawlHostPolicy.host) == "example.test",
        )
    ).one()
    assert policy.next_fetch_after is not None
    skip_health = policy.metadata_json["frontier_skip_health"]
    assert skip_health["consecutive_same_kind"] == 2
    assert skip_health["last_backoff_reason"] == "robots_disallow_cluster"

    urls = db_session.scalars(
        select(WebCrawlUrl)
        .where(WebCrawlUrl.corpus_id == corpus.id)
        .order_by(WebCrawlUrl.canonical_url)
    ).all()
    assert [url.status for url in urls] == ["skipped", "skipped", "queued", "queued"]
    assert all(url.next_fetch_after is not None for url in urls[2:])


def test_non_host_health_skips_do_not_back_off_host(
    db_session: Session,
    project: Project,
    tmp_path: Path,
) -> None:
    corpus = create_corpus(db_session, project_id=project.id, name="Allowed host sports web")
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
                allowed_hosts=frozenset({"other.test"}),
                enforce_public_network_targets=False,
            ),
        )
        result = crawler.run(corpus_id=corpus.id, seed_urls=["https://example.test/blocked"])

    assert result.skipped_count == 1
    assert not db_session.scalars(
        select(WebCrawlHostPolicy).where(WebCrawlHostPolicy.corpus_id == corpus.id)
    ).all()
