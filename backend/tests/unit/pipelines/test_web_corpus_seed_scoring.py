from __future__ import annotations

import pytest
from sqlmodel import Session, select

from backend.models.projects.projects import Project
from backend.models.web_corpus import WebCrawlUrl
from backend.modules.web_corpus.service import create_corpus, enqueue_seed_urls

pytestmark = pytest.mark.unit


def test_operator_seed_urls_keep_seed_score_floor(
    db_session: Session,
    project: Project,
) -> None:
    corpus = create_corpus(db_session, project_id=project.id, name="Operator seed corpus")

    seed_count, queued_count = enqueue_seed_urls(
        db_session,
        corpus=corpus,
        seed_urls=["https://example.test/sitemap.xml"],
    )

    assert (seed_count, queued_count) == (1, 1)
    frontier = db_session.scalars(select(WebCrawlUrl)).one()
    assert frontier.frontier_score >= 0.85
    assert "operator_seed" in frontier.metadata_json["frontier"]["reasons"]
    assert "seed_kind:url" in frontier.metadata_json["frontier"]["reasons"]


def test_robots_sitemap_seed_urls_use_candidate_scoring(
    db_session: Session,
    project: Project,
) -> None:
    corpus = create_corpus(
        db_session,
        project_id=project.id,
        name="Robots sitemap corpus",
        default_crawl_config={"frontier_quality_terms": ["college sports"]},
    )

    seed_count, queued_count = enqueue_seed_urls(
        db_session,
        corpus=corpus,
        seed_urls=["https://example.test/sitemap.xml"],
        seed_kind="robots_sitemap",
    )

    assert (seed_count, queued_count) == (1, 1)
    frontier = db_session.scalars(select(WebCrawlUrl)).one()
    assert frontier.frontier_score == pytest.approx(0.15)
    assert "operator_seed" not in frontier.metadata_json["frontier"]["reasons"]
    assert "no_focus_match" in frontier.metadata_json["frontier"]["reasons"]
    assert "seed_kind:robots_sitemap" in frontier.metadata_json["frontier"]["reasons"]
