from __future__ import annotations

from datetime import timedelta

import pytest
from sqlmodel import Session, select

from backend.models.base import utcnow
from backend.models.projects.projects import Project
from backend.models.web_corpus import (
    WebCrawlFetch,
    WebCrawlHostPolicy,
    WebCrawlRun,
    WebCrawlUrl,
)
from backend.modules.web_corpus.config import CrawlConfig
from backend.modules.web_corpus.frontier import next_frontier_batch
from backend.modules.web_corpus.frontier_classification import (
    page_class_for_url,
    source_family_for_host,
)
from backend.modules.web_corpus.frontier_feedback import (
    FrontierFeedback,
    frontier_feedback_from_report,
)
from backend.modules.web_corpus.reporting import build_web_corpus_report
from backend.modules.web_corpus.service import create_corpus, rescore_queued_frontier

pytestmark = pytest.mark.unit


class _ReadyRobots:
    def host_ready(self, **_kwargs) -> bool:
        return True


def test_frontier_budget_helpers_are_generic() -> None:
    assert source_family_for_host("aggieswire.usatoday.com") == "usatoday.com"
    assert source_family_for_host("news.bbc.co.uk") == "bbc.co.uk"
    assert page_class_for_url("https://example.test/category/nil/page/2/") == "listing"
    assert page_class_for_url("https://example.test/story/sports/nil/123/") == "article"


def test_next_frontier_batch_caps_source_family_and_page_class(
    db_session: Session,
    project: Project,
) -> None:
    corpus = create_corpus(db_session, project_id=project.id, name="Budgeted frontier corpus")
    urls = [
        ("https://a.usatoday.com/story/sports/college/1", "a.usatoday.com", "a"),
        ("https://b.usatoday.com/story/sports/college/2", "b.usatoday.com", "b"),
        ("https://c.usatoday.com/story/sports/college/3", "c.usatoday.com", "c"),
        ("https://local.test/category/nil/page/1/", "local.test", "listing-1"),
        ("https://other.test/category/nil/page/2/", "other.test", "listing-2"),
        ("https://ready.test/story/sports/college/ok", "ready.test", "ready"),
    ]
    for index, (url, host, url_hash) in enumerate(urls):
        db_session.add(
            WebCrawlUrl(
                tenant_id=corpus.tenant_id,
                corpus_id=corpus.id,
                project_id=corpus.project_id,
                url=url,
                canonical_url=url,
                url_hash=url_hash,
                host=host,
                status="queued",
                priority=100 - index,
                frontier_score=0.9,
            )
        )
    db_session.commit()

    batch = next_frontier_batch(
        session=db_session,
        corpus=corpus,
        config=CrawlConfig(
            max_pages=10,
            frontier_candidate_batch_size=20,
            frontier_max_requests_per_host_batch=10,
            frontier_max_requests_per_source_family_batch=2,
            frontier_page_class_batch_limits={"listing": 1},
        ),
        robots=_ReadyRobots(),  # type: ignore[arg-type]
        limit=10,
    )

    selected = {row.url_hash for row in batch}
    assert len(selected & {"a", "b", "c"}) == 2
    assert len(selected & {"listing-1", "listing-2"}) == 1
    assert "ready" in selected


def test_next_frontier_batch_excludes_host_policy_delayed_hosts(
    db_session: Session,
    project: Project,
) -> None:
    corpus = create_corpus(db_session, project_id=project.id, name="Host-ready frontier corpus")
    future = utcnow() + timedelta(hours=1)
    db_session.add(
        WebCrawlHostPolicy(
            tenant_id=corpus.tenant_id,
            corpus_id=corpus.id,
            project_id=corpus.project_id,
            host="cooldown.test",
            next_fetch_after=future,
        )
    )
    for index in range(50):
        url = f"https://cooldown.test/story/{index}"
        db_session.add(
            WebCrawlUrl(
                tenant_id=corpus.tenant_id,
                corpus_id=corpus.id,
                project_id=corpus.project_id,
                url=url,
                canonical_url=url,
                url_hash=f"cooldown-{index}",
                host="cooldown.test",
                status="queued",
                priority=100,
                frontier_score=1.0,
            )
        )
    db_session.add(
        WebCrawlUrl(
            tenant_id=corpus.tenant_id,
            corpus_id=corpus.id,
            project_id=corpus.project_id,
            url="https://ready.test/story/ok",
            canonical_url="https://ready.test/story/ok",
            url_hash="ready",
            host="ready.test",
            status="queued",
            priority=1,
            frontier_score=0.5,
        )
    )
    db_session.commit()

    batch = next_frontier_batch(
        session=db_session,
        corpus=corpus,
        config=CrawlConfig(max_pages=10, frontier_candidate_batch_size=10),
        robots=_ReadyRobots(),  # type: ignore[arg-type]
        limit=10,
    )

    assert [row.url_hash for row in batch] == ["ready"]


def test_rescore_persists_frontier_budget_metadata(
    db_session: Session,
    project: Project,
) -> None:
    corpus = create_corpus(db_session, project_id=project.id, name="Budget metadata corpus")
    db_session.add(
        WebCrawlUrl(
            tenant_id=corpus.tenant_id,
            corpus_id=corpus.id,
            project_id=corpus.project_id,
            url="https://news.usatoday.com/category/nil/page/2/",
            canonical_url="https://news.usatoday.com/category/nil/page/2/",
            url_hash="budget-metadata",
            host="news.usatoday.com",
            status="queued",
            priority=0,
            frontier_score=0,
        )
    )
    db_session.commit()

    assert rescore_queued_frontier(db_session, corpus=corpus, focus_terms=("nil",)) == 1

    row = db_session.scalars(select(WebCrawlUrl).where(WebCrawlUrl.corpus_id == corpus.id)).one()
    frontier = row.metadata_json["frontier"]
    assert frontier["source_family"] == "usatoday.com"
    assert frontier["page_class"] == "listing"


def test_rescore_applies_corpus_derived_frontier_feedback(
    db_session: Session,
    project: Project,
) -> None:
    corpus = create_corpus(db_session, project_id=project.id, name="Feedback corpus")
    article = WebCrawlUrl(
        tenant_id=corpus.tenant_id,
        corpus_id=corpus.id,
        project_id=corpus.project_id,
        url="https://example.test/story/sports/nil/1",
        canonical_url="https://example.test/story/sports/nil/1",
        url_hash="article",
        host="example.test",
        status="queued",
        priority=0,
        frontier_score=0,
    )
    sitemap = WebCrawlUrl(
        tenant_id=corpus.tenant_id,
        corpus_id=corpus.id,
        project_id=corpus.project_id,
        url="https://example.test/sitemap.xml",
        canonical_url="https://example.test/sitemap.xml",
        url_hash="sitemap",
        host="example.test",
        status="queued",
        priority=0,
        frontier_score=0,
    )
    db_session.add_all([article, sitemap])
    db_session.commit()

    count = rescore_queued_frontier(
        db_session,
        corpus=corpus,
        feedback=FrontierFeedback(page_class_penalties={"sitemap": 0.30}),
    )

    assert count == 2
    rows = {
        row.url_hash: row
        for row in db_session.scalars(select(WebCrawlUrl).where(WebCrawlUrl.corpus_id == corpus.id))
    }
    assert rows["sitemap"].frontier_score < rows["article"].frontier_score
    frontier = rows["sitemap"].metadata_json["frontier"]
    assert frontier["reasons"][-1] == "frontier_feedback"
    assert frontier["signals"]["feedback_page_class_penalty"] == 0.3


def test_next_frontier_batch_applies_live_feedback_before_selection(
    db_session: Session,
    project: Project,
) -> None:
    corpus = create_corpus(db_session, project_id=project.id, name="Live feedback corpus")
    sitemap = WebCrawlUrl(
        tenant_id=corpus.tenant_id,
        corpus_id=corpus.id,
        project_id=corpus.project_id,
        url="https://example.test/sitemap.xml",
        canonical_url="https://example.test/sitemap.xml",
        url_hash="sitemap",
        host="example.test",
        status="queued",
        priority=90,
        frontier_score=0.5,
    )
    article = WebCrawlUrl(
        tenant_id=corpus.tenant_id,
        corpus_id=corpus.id,
        project_id=corpus.project_id,
        url="https://example.test/story/sports/nil/1",
        canonical_url="https://example.test/story/sports/nil/1",
        url_hash="article",
        host="example.test",
        status="queued",
        priority=80,
        frontier_score=0.4,
    )
    db_session.add_all([sitemap, article])
    db_session.commit()

    batch = next_frontier_batch(
        session=db_session,
        corpus=corpus,
        config=CrawlConfig(
            max_pages=10,
            min_frontier_score=0.3,
            frontier_feedback=FrontierFeedback(page_class_penalties={"sitemap": 0.4}),
        ),
        robots=_ReadyRobots(),  # type: ignore[arg-type]
        limit=10,
    )

    assert [row.url_hash for row in batch] == ["article"]
    db_session.refresh(sitemap)
    assert sitemap.frontier_score == pytest.approx(0.1)
    frontier = sitemap.metadata_json["frontier"]
    assert frontier["live_feedback"] is True
    assert frontier["signals"]["feedback_page_class_penalty"] == 0.4


def test_frontier_feedback_from_report_derives_generic_penalties() -> None:
    feedback = frontier_feedback_from_report(
        {
            "quality_summary": {"boilerplate_title_duplicate_share": 0.8},
            "canonical_summary": {
                "title_duplicate_fetch_page_class_counts": {
                    "sitemap": 600,
                    "article": 300,
                },
                "top_boilerplate_title_clusters": [
                    {
                        "size": 500,
                        "source_families": ["example.test", "other.test"],
                        "source_family_count": 2,
                    }
                ],
                "content_title_duplicate_fetch_source_family_counts": {
                    "wire.test": 120,
                    "small.test": 20,
                    "spread.test": 10,
                },
            },
        }
    )

    assert feedback.page_class_penalties["sitemap"] > 0
    assert "article" not in feedback.page_class_penalties
    assert feedback.source_family_penalties["example.test"] > 0
    assert feedback.source_family_penalties["wire.test"] > 0
    assert "small.test" not in feedback.source_family_penalties
    assert "duplicate_page_class_feedback" in feedback.reasons


def test_frontier_feedback_penalizes_diffuse_syndication_pockets() -> None:
    feedback = frontier_feedback_from_report(
        {
            "canonical_summary": {
                "content_title_duplicate_fetch_source_family_counts": {
                    "syndicated-a.test": 90,
                    "syndicated-b.test": 80,
                    "long-tail.test": 3800,
                }
            }
        }
    )

    assert feedback.source_family_penalties["syndicated-a.test"] > 0
    assert feedback.source_family_penalties["syndicated-b.test"] > 0


def test_report_includes_source_family_and_page_class_distribution(
    db_session: Session,
    project: Project,
) -> None:
    corpus = create_corpus(db_session, project_id=project.id, name="Budget report corpus")
    run = WebCrawlRun(tenant_id=corpus.tenant_id, corpus_id=corpus.id, project_id=corpus.project_id)
    article = _frontier(corpus, "https://a.usatoday.com/story/sports/nil/1", "a")
    listing = _frontier(corpus, "https://b.usatoday.com/category/nil/page/2/", "b")
    queued = _frontier(corpus, "https://example.test/sitemap.xml", "queued", status="queued")
    db_session.add(run)
    db_session.add(article)
    db_session.add(listing)
    db_session.add(queued)
    db_session.flush()
    for frontier in (article, listing):
        db_session.add(
            WebCrawlFetch(
                tenant_id=corpus.tenant_id,
                corpus_id=corpus.id,
                project_id=corpus.project_id,
                run_id=run.id,
                url_id=frontier.id,
                requested_url=frontier.canonical_url,
                final_url=frontier.canonical_url,
                final_url_hash=frontier.url_hash,
                status="success",
            )
        )
    db_session.commit()

    report = build_web_corpus_report(session=db_session, corpus_id=corpus.id)
    payload = report.as_dict()

    assert payload["top_fetched_source_families"][0] == {
        "source_family": "usatoday.com",
        "successful_fetches": 2,
    }
    assert payload["fetched_page_class_counts"]["article"] == 1
    assert payload["fetched_page_class_counts"]["listing"] == 1
    assert payload["queued_page_class_sample"]["counts"]["sitemap"] == 1


def test_web_corpus_report_includes_canonical_duplicate_summary(
    db_session: Session,
    project: Project,
) -> None:
    corpus = create_corpus(db_session, project_id=project.id, name="Duplicate summary corpus")
    run = WebCrawlRun(
        tenant_id=corpus.tenant_id,
        corpus_id=corpus.id,
        project_id=corpus.project_id,
        status="completed",
    )
    db_session.add(run)
    duplicate_a = _frontier(corpus, "https://local-a.test/sports/story", "hash-a")
    duplicate_b = _frontier(corpus, "https://local-b.test/sports/story", "hash-b")
    title_a = _frontier(corpus, "https://wire-a.test/nil/story", "hash-c")
    title_b = _frontier(corpus, "https://wire-b.test/nil/story", "hash-d")
    unique = _frontier(corpus, "https://unique.test/nil/story", "hash-e")
    db_session.add_all([duplicate_a, duplicate_b, title_a, title_b, unique])
    db_session.flush()
    for frontier, content_hash, title in (
        (duplicate_a, "same-content", "Shared content title"),
        (duplicate_b, "same-content", "Shared content title"),
        (title_a, "title-a-content", "Zoning reform update | Wire A"),
        (title_b, "title-b-content", "Zoning reform update - Wire B"),
        (unique, "unique-content", "Unique title"),
    ):
        db_session.add(
            WebCrawlFetch(
                tenant_id=corpus.tenant_id,
                corpus_id=corpus.id,
                project_id=corpus.project_id,
                run_id=run.id,
                url_id=frontier.id,
                requested_url=frontier.canonical_url,
                final_url=frontier.canonical_url,
                final_url_hash=frontier.url_hash,
                status="success",
                content_hash=content_hash,
                title=title,
                extracted_text_chars=100,
                quality_score=0.8,
            )
        )
    db_session.commit()

    payload = build_web_corpus_report(session=db_session, corpus_id=corpus.id).as_dict()
    summary = payload["canonical_summary"]

    assert summary["exact_content_duplicate_clusters"] == 1
    assert summary["exact_content_duplicate_fetches"] == 2
    assert summary["largest_exact_content_cluster"] == 2
    assert summary["top_exact_content_clusters"][0]["size"] == 2
    assert summary["top_exact_content_clusters"][0]["unique_url_count"] == 2
    assert summary["top_exact_content_clusters"][0]["source_family_count"] == 2
    assert summary["title_duplicate_clusters"] == 2
    assert summary["title_duplicate_fetches"] == 4
    assert summary["largest_title_cluster"] == 2
    assert summary["top_title_clusters"][0]["size"] == 2
    assert summary["title_duplicate_fetch_page_class_counts"]["article"] == 4
    assert summary["title_duplicate_fetch_source_family_counts"] == {
        "local-a.test": 1,
        "local-b.test": 1,
        "wire-a.test": 1,
        "wire-b.test": 1,
    }
    assert summary["content_title_duplicate_fetch_source_family_counts"] == {
        "local-a.test": 1,
        "local-b.test": 1,
        "wire-a.test": 1,
        "wire-b.test": 1,
    }
    assert summary["top_content_title_clusters"][0]["quality_bucket"] == "content"
    assert payload["quality_summary"]["content_fetches"] == 5
    assert payload["quality_summary"]["content_title_duplicate_fetches"] == 4
    assert payload["quality_summary"]["content_title_duplicate_share"] == 0.8


def _frontier(corpus, url: str, url_hash: str, *, status: str = "fetched") -> WebCrawlUrl:
    host = url.split("/")[2]
    return WebCrawlUrl(
        tenant_id=corpus.tenant_id,
        corpus_id=corpus.id,
        project_id=corpus.project_id,
        url=url,
        canonical_url=url,
        url_hash=url_hash,
        host=host,
        status=status,
        priority=100,
        frontier_score=0.9,
    )
