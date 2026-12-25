from __future__ import annotations

import hashlib
from pathlib import Path

import httpx
import pytest
from sqlalchemy import func
from sqlmodel import Session, col, select

from backend.models.projects.projects import Project
from backend.models.web_corpus import WebCrawlHostPolicy, WebCrawlUrl
from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.modules.web_corpus.config import CrawlConfig
from backend.modules.web_corpus.crawler import WebCrawler
from backend.modules.web_corpus.service import create_corpus

pytestmark = pytest.mark.unit


def test_rate_limit_response_backs_off_host_and_scans_onward(
    db_session: Session,
    project: Project,
    tmp_path: Path,
) -> None:
    corpus = create_corpus(db_session, project_id=project.id, name="Host backoff")
    _add_frontier(db_session, corpus, "https://rate.test/a", priority=100)
    delayed = _add_frontier(db_session, corpus, "https://rate.test/b", priority=99)
    ready = _add_frontier(db_session, corpus, "https://ready.test/c", priority=98)
    db_session.commit()

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "rate.test":
            return httpx.Response(
                429,
                headers={"retry-after": "120", "content-type": "text/html"},
                text="<html><body>rate limited</body></html>",
            )
        return httpx.Response(200, headers={"content-type": "text/html"}, text="ready")

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        crawler = WebCrawler(
            session=db_session,
            storage=LocalFilesystemBackend(tmp_path),
            client=client,
            config=CrawlConfig(
                max_pages=2,
                respect_robots=False,
                enforce_public_network_targets=False,
                host_rate_limit_backoff_seconds=1,
            ),
        )
        result = crawler.run(corpus_id=corpus.id)

    assert result.failed_count == 1
    assert result.fetched_count == 1
    db_session.refresh(delayed)
    db_session.refresh(ready)
    assert delayed.status == "queued"
    assert delayed.next_fetch_after is not None
    assert ready.status == "fetched"

    policy = _host_policy(db_session, corpus.id, "rate.test")
    assert policy.next_fetch_after is not None
    health = policy.metadata_json["host_health"]
    assert health["last_backoff_reason"] == "rate_limited"
    assert health["last_backoff_seconds"] == 120.0
    assert health["status_code_counts"]["429"] == 1


def test_repeated_not_found_responses_back_off_host(
    db_session: Session,
    project: Project,
    tmp_path: Path,
) -> None:
    corpus = create_corpus(db_session, project_id=project.id, name="Not found backoff")
    for index in range(4):
        _add_frontier(db_session, corpus, f"https://missing.test/{index}", priority=100 - index)
    ready = _add_frontier(db_session, corpus, "https://ready.test/ok", priority=50)
    db_session.commit()

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "missing.test":
            return httpx.Response(404, headers={"content-type": "text/html"}, text="missing")
        return httpx.Response(200, headers={"content-type": "text/html"}, text="ready")

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        crawler = WebCrawler(
            session=db_session,
            storage=LocalFilesystemBackend(tmp_path),
            client=client,
            config=CrawlConfig(
                max_pages=4,
                respect_robots=False,
                enforce_public_network_targets=False,
                host_error_backoff_threshold=3,
                host_error_backoff_seconds=600,
            ),
        )
        result = crawler.run(corpus_id=corpus.id)

    assert result.failed_count == 3
    assert result.fetched_count == 1
    db_session.refresh(ready)
    assert ready.status == "fetched"
    delayed_count = db_session.scalar(
        select(func.count())
        .select_from(WebCrawlUrl)
        .where(WebCrawlUrl.corpus_id == corpus.id)
        .where(WebCrawlUrl.host == "missing.test")
        .where(WebCrawlUrl.status == "queued")
        .where(col(WebCrawlUrl.next_fetch_after).is_not(None))
    )
    assert delayed_count == 1

    policy = _host_policy(db_session, corpus.id, "missing.test")
    assert policy.metadata_json["host_health"]["last_backoff_reason"] == "not_found_cluster"
    assert policy.metadata_json["host_health"]["consecutive_not_found"] == 3


def _add_frontier(db_session: Session, corpus, url: str, *, priority: int) -> WebCrawlUrl:
    host = httpx.URL(url).host
    assert host is not None
    row = WebCrawlUrl(
        tenant_id=corpus.tenant_id,
        corpus_id=corpus.id,
        project_id=corpus.project_id,
        url=url,
        canonical_url=url,
        url_hash=hashlib.sha256(url.encode("utf-8")).hexdigest(),
        host=host,
        status="queued",
        priority=priority,
        frontier_score=0.9,
    )
    db_session.add(row)
    return row


def _host_policy(db_session: Session, corpus_id, host: str) -> WebCrawlHostPolicy:
    return db_session.scalars(
        select(WebCrawlHostPolicy)
        .where(WebCrawlHostPolicy.corpus_id == corpus_id)
        .where(WebCrawlHostPolicy.host == host)
    ).one()
