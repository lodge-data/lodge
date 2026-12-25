"""Integration tests for the private founder web-corpus control plane."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.config import settings
from backend.models.projects.projects import Project
from backend.models.web_corpus import WebCorpus, WebCrawlFetch, WebCrawlRun, WebCrawlUrl

pytestmark = pytest.mark.integration


def test_foundry_corpus_list_hidden_when_control_plane_disabled(
    admin_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "internal_control_plane_enabled", False)

    res = admin_client.get("/api/foundry/web-corpora")

    assert res.status_code == 404


def test_foundry_corpus_list_returns_operator_summary(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "internal_control_plane_enabled", True)
    corpus = WebCorpus(
        project_id=project.id,
        name="Athletics public web",
        description="Founder crawl lake probe",
        default_crawl_config={"max_depth": 4},
    )
    db_session.add(corpus)
    db_session.commit()
    db_session.refresh(corpus)

    run = WebCrawlRun(
        corpus_id=corpus.id,
        project_id=project.id,
        status="completed",
        fetched_count=1,
        max_pages=1000,
        max_depth=4,
    )
    queued_url = WebCrawlUrl(
        corpus_id=corpus.id,
        project_id=project.id,
        url="https://example.edu/sports",
        canonical_url="https://example.edu/sports",
        url_hash="queued-" + uuid.uuid4().hex[:57],
        host="example.edu",
        status="queued",
        frontier_score=0.92,
    )
    fetched_url = WebCrawlUrl(
        corpus_id=corpus.id,
        project_id=project.id,
        url="https://example.edu/sports/news",
        canonical_url="https://example.edu/sports/news",
        url_hash="fetched-" + uuid.uuid4().hex[:56],
        host="example.edu",
        status="fetched",
        frontier_score=0.88,
    )
    db_session.add_all([run, queued_url, fetched_url])
    db_session.commit()
    db_session.refresh(run)
    db_session.refresh(fetched_url)

    db_session.add(
        WebCrawlFetch(
            corpus_id=corpus.id,
            project_id=project.id,
            run_id=run.id,
            url_id=fetched_url.id,
            requested_url=fetched_url.url,
            final_url=fetched_url.url,
            status="success",
            status_code=200,
            content_length=1024,
            title="Example Sports",
            quality_score=0.81,
        )
    )
    db_session.commit()

    res = admin_client.get("/api/foundry/web-corpora")

    assert res.status_code == 200, res.text
    body = res.json()
    assert body["total"] == 1
    assert body["items"][0]["name"] == "Athletics public web"
    assert body["items"][0]["project_name"] == project.name
    assert body["items"][0]["frontier_urls"] == 2
    assert body["items"][0]["successful_fetches"] == 1
    assert body["items"][0]["queued_urls"] == 1
    assert body["items"][0]["fetched_host_count"] == 1
