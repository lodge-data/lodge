from __future__ import annotations

from sqlmodel import Session, select

from backend.models.projects.projects import Project
from backend.models.web_corpus import WebCrawlFetch, WebCrawlRun, WebCrawlUrl
from backend.modules.web_corpus.config import CrawlConfig
from backend.modules.web_corpus.discovery import LinkDiscovery
from backend.modules.web_corpus.extract import ExtractedLink, ExtractedPage
from backend.modules.web_corpus.frontier_feedback import FrontierFeedback
from backend.modules.web_corpus.service import create_corpus
from backend.modules.web_corpus.url import canonicalize_url


def test_link_discovery_applies_live_frontier_feedback_before_enqueue(
    db_session: Session,
    project: Project,
) -> None:
    corpus = create_corpus(db_session, project_id=project.id, name="Discovery feedback corpus")
    source_url = canonicalize_url("https://example.test/start")
    target_url = canonicalize_url("https://example.test/sitemap.xml")
    run = WebCrawlRun(
        tenant_id=corpus.tenant_id,
        corpus_id=corpus.id,
        project_id=corpus.project_id,
    )
    source = WebCrawlUrl(
        tenant_id=corpus.tenant_id,
        corpus_id=corpus.id,
        project_id=corpus.project_id,
        url=source_url.url,
        canonical_url=source_url.url,
        url_hash=source_url.url_hash,
        host=source_url.host,
        depth=0,
        priority=100,
        frontier_score=1.0,
        status="fetched",
    )
    db_session.add(run)
    db_session.add(source)
    db_session.flush()
    fetch = WebCrawlFetch(
        tenant_id=corpus.tenant_id,
        corpus_id=corpus.id,
        project_id=corpus.project_id,
        run_id=run.id,
        url_id=source.id,
        requested_url=source_url.url,
        final_url=source_url.url,
        final_url_hash=source_url.url_hash,
    )
    db_session.add(fetch)
    db_session.flush()

    discovered, enqueued = LinkDiscovery(
        session=db_session,
        config=CrawlConfig(
            min_frontier_score=0.05,
            frontier_feedback=FrontierFeedback(page_class_penalties={"sitemap": 0.4}),
        ),
    ).persist_and_enqueue_links(
        corpus=corpus,
        source=source,
        fetch=fetch,
        base_url=source_url.url,
        extracted=ExtractedPage(
            title="Start",
            text="Start",
            links=(ExtractedLink(href=target_url.url, anchor_text="Sitemap"),),
        ),
    )

    target_frontier = db_session.scalars(
        select(WebCrawlUrl)
        .where(WebCrawlUrl.corpus_id == corpus.id)
        .where(WebCrawlUrl.url_hash == target_url.url_hash)
    ).first()
    assert discovered == 1
    assert enqueued == 0
    assert target_frontier is None
