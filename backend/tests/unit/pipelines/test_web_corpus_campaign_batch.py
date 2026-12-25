from __future__ import annotations

from pathlib import Path

import httpx
import pytest
from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.modules.web_corpus.campaign_batch import CampaignBatchConfig, run_campaign_batches
from backend.modules.web_corpus.campaign_profile import upsert_campaign_profile
from backend.modules.web_corpus.config import CrawlConfig
from backend.modules.web_corpus.service import create_corpus

pytestmark = pytest.mark.unit


def test_campaign_batches_continue_until_successful_fetch_target(
    db_session: Session,
    project: Project,
    tmp_path: Path,
) -> None:
    corpus = create_corpus(db_session, project_id=project.id, name="Batch campaign corpus")
    profile_result = upsert_campaign_profile(
        session=db_session,
        corpus_id=corpus.id,
        payload={
            "name": "batch-profile",
            "vertical": "research",
            "focus_terms": ["dataset"],
        },
    )
    db_session.commit()
    db_session.refresh(profile_result.profile)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/one":
            return httpx.Response(
                200,
                headers={"content-type": "text/html; charset=utf-8"},
                text="<html><body><h1>Dataset one</h1><a href='/two'>Two</a></body></html>",
            )
        if request.url.path == "/two":
            return httpx.Response(
                200,
                headers={"content-type": "text/html; charset=utf-8"},
                text="<html><body><h1>Dataset two</h1></body></html>",
            )
        return httpx.Response(404, text="not found")

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        result = run_campaign_batches(
            session=db_session,
            storage=LocalFilesystemBackend(tmp_path),
            client=client,
            corpus_id=corpus.id,
            profile=profile_result.profile,
            config=CampaignBatchConfig(
                seed_urls=("https://example.test/one",),
                crawl_config=CrawlConfig(
                    max_pages=1,
                    respect_robots=False,
                    enforce_public_network_targets=False,
                ),
                max_batches=5,
                target_successful_fetches=2,
            ),
        )

    assert len(result.crawl_batches) == 2
    assert result.final_workflow is None
    assert result.stop_reason == "target_successful_fetches_reached"
    assert result.final_report.totals["successful_fetches"] == 2
    assert result.final_report.frontier_status_counts["fetched"] == 2


def test_campaign_batches_cap_last_crawl_to_remaining_success_target(
    db_session: Session,
    project: Project,
    tmp_path: Path,
) -> None:
    corpus = create_corpus(db_session, project_id=project.id, name="Target cap corpus")
    profile_result = upsert_campaign_profile(
        session=db_session,
        corpus_id=corpus.id,
        payload={
            "name": "target-cap-profile",
            "vertical": "research",
            "focus_terms": ["dataset"],
        },
    )
    db_session.commit()
    db_session.refresh(profile_result.profile)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/one":
            return httpx.Response(
                200,
                headers={"content-type": "text/html; charset=utf-8"},
                text=(
                    "<html><body><h1>Dataset one</h1>"
                    "<a href='/two'>Dataset two</a>"
                    "<a href='/three'>Dataset three</a>"
                    "</body></html>"
                ),
            )
        if request.url.path == "/two":
            return httpx.Response(
                200,
                headers={"content-type": "text/html; charset=utf-8"},
                text="<html><body><h1>Dataset two</h1></body></html>",
            )
        if request.url.path == "/three":
            return httpx.Response(
                200,
                headers={"content-type": "text/html; charset=utf-8"},
                text="<html><body><h1>Dataset three</h1></body></html>",
            )
        return httpx.Response(404, text="not found")

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        result = run_campaign_batches(
            session=db_session,
            storage=LocalFilesystemBackend(tmp_path),
            client=client,
            corpus_id=corpus.id,
            profile=profile_result.profile,
            config=CampaignBatchConfig(
                seed_urls=("https://example.test/one",),
                crawl_config=CrawlConfig(
                    max_pages=10,
                    respect_robots=False,
                    enforce_public_network_targets=False,
                ),
                max_batches=5,
                target_successful_fetches=2,
            ),
        )

    assert len(result.crawl_batches) == 1
    assert result.crawl_batches[0].crawl is not None
    assert result.crawl_batches[0].crawl.fetched_count == 2
    assert result.stop_reason == "target_successful_fetches_reached"
    assert result.final_report.totals["successful_fetches"] == 2
