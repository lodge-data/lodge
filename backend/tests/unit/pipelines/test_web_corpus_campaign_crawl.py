from __future__ import annotations

from pathlib import Path

import httpx
import pytest
from sqlmodel import Session, select

from backend.models.projects.projects import Project
from backend.models.web_corpus import WebCrawlUrl
from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.modules.web_corpus.campaign_profile import upsert_campaign_profile
from backend.modules.web_corpus.campaign_run import CampaignWorkflowConfig, run_campaign_workflow
from backend.modules.web_corpus.config import CrawlConfig
from backend.modules.web_corpus.service import create_corpus
from backend.modules.web_corpus.url import canonicalize_url

pytestmark = pytest.mark.unit


def test_campaign_profile_crawl_defaults_apply_to_frontier_scoring(
    db_session: Session,
    project: Project,
    tmp_path: Path,
) -> None:
    corpus = create_corpus(db_session, project_id=project.id, name="Profile crawl defaults corpus")
    profile_result = upsert_campaign_profile(
        session=db_session,
        corpus_id=corpus.id,
        payload={
            "name": "crawl-defaults",
            "vertical": "research",
            "focus_terms": ["report"],
            "crawl_config": {"min_frontier_score": 0.5},
        },
    )
    db_session.commit()
    db_session.refresh(profile_result.profile)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/start":
            return httpx.Response(
                200,
                headers={"content-type": "text/html; charset=utf-8"},
                text="<html><body><a href='/assets/photo.jpg'>Photo</a></body></html>",
            )
        return httpx.Response(404, text="not found")

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        result = run_campaign_workflow(
            session=db_session,
            storage=LocalFilesystemBackend(tmp_path),
            client=client,
            corpus_id=corpus.id,
            profile=profile_result.profile,
            config=CampaignWorkflowConfig(
                seed_urls=("https://example.test/start",),
                crawl_config=CrawlConfig(
                    max_pages=1,
                    respect_robots=False,
                    enforce_public_network_targets=False,
                ),
            ),
        )

    target = canonicalize_url("https://example.test/assets/photo.jpg")
    queued = db_session.scalars(
        select(WebCrawlUrl)
        .where(WebCrawlUrl.corpus_id == corpus.id)
        .where(WebCrawlUrl.url_hash == target.url_hash)
    ).first()
    assert result.crawl is not None
    assert result.crawl.fetched_count == 1
    assert result.crawl.discovered_count == 1
    assert queued is None


def test_campaign_profile_crawl_defaults_apply_to_host_backoff(
    db_session: Session,
    project: Project,
    tmp_path: Path,
) -> None:
    corpus = create_corpus(db_session, project_id=project.id, name="Profile host backoff corpus")
    profile_result = upsert_campaign_profile(
        session=db_session,
        corpus_id=corpus.id,
        payload={
            "name": "host-backoff-defaults",
            "vertical": "research",
            "focus_terms": ["report"],
            "crawl_config": {
                "host_error_backoff_threshold": 1,
                "host_error_backoff_seconds": 777,
            },
        },
    )
    db_session.commit()
    db_session.refresh(profile_result.profile)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "missing.test":
            return httpx.Response(404, headers={"content-type": "text/html"}, text="missing")
        return httpx.Response(200, headers={"content-type": "text/html"}, text="ready")

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        result = run_campaign_workflow(
            session=db_session,
            storage=LocalFilesystemBackend(tmp_path),
            client=client,
            corpus_id=corpus.id,
            profile=profile_result.profile,
            config=CampaignWorkflowConfig(
                seed_urls=(
                    "https://missing.test/a",
                    "https://missing.test/b",
                    "https://ready.test/c",
                ),
                crawl_config=CrawlConfig(
                    max_pages=2,
                    respect_robots=False,
                    enforce_public_network_targets=False,
                ),
            ),
        )

    assert result.crawl is not None
    assert result.crawl.failed_count == 1
    assert result.crawl.fetched_count == 1
    delayed = db_session.scalars(
        select(WebCrawlUrl)
        .where(WebCrawlUrl.corpus_id == corpus.id)
        .where(WebCrawlUrl.canonical_url == "https://missing.test/b")
    ).one()
    assert delayed.next_fetch_after is not None
