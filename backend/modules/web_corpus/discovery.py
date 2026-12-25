"""Discovered-link persistence and frontier enqueueing for web corpus crawls."""

from __future__ import annotations

import logging

from sqlalchemy.exc import DataError, IntegrityError
from sqlmodel import Session, select

from backend.models.web_corpus import WebCorpus, WebCrawlFetch, WebCrawlLink, WebCrawlUrl
from backend.modules.web_corpus.config import CrawlConfig
from backend.modules.web_corpus.extract import ExtractedLink, ExtractedPage
from backend.modules.web_corpus.frontier_classification import frontier_budget_metadata
from backend.modules.web_corpus.frontier_feedback import apply_frontier_feedback
from backend.modules.web_corpus.quality import score_url_candidate
from backend.modules.web_corpus.seed_lineage import (
    discovery_lineage_payload,
    merge_lineage_into_metadata,
)
from backend.modules.web_corpus.url import CanonicalUrl, UrlRejected, canonicalize_url

logger = logging.getLogger(__name__)

MAX_LINK_ANCHOR_TEXT_CHARS = 512
MAX_LINK_REL_CHARS = 256


class LinkDiscovery:
    """Persist crawl edges and enqueue frontier URLs from extracted page links."""

    def __init__(self, *, session: Session, config: CrawlConfig) -> None:
        self.session = session
        self.config = config

    def persist_and_enqueue_links(
        self,
        *,
        corpus: WebCorpus,
        source: WebCrawlUrl,
        fetch: WebCrawlFetch,
        base_url: str,
        extracted: ExtractedPage,
    ) -> tuple[int, int]:
        discovered = 0
        enqueued = 0
        seen_links: set[str] = set()
        for link in extracted.links[: self.config.max_links_per_page]:
            try:
                target = canonicalize_url(link.href, base_url=base_url)
            except UrlRejected:
                continue
            if target.url_hash in seen_links:
                continue
            seen_links.add(target.url_hash)
            discovered += 1
            self._insert_link(corpus=corpus, source=source, fetch=fetch, target=target, link=link)
            if self._should_enqueue(source=source, target=target):
                created = self._enqueue_discovered_url(
                    corpus=corpus,
                    source=source,
                    fetch=fetch,
                    target=target,
                    link=link,
                )
                if created:
                    enqueued += 1
        return discovered, enqueued

    def _insert_link(
        self,
        *,
        corpus: WebCorpus,
        source: WebCrawlUrl,
        fetch: WebCrawlFetch,
        target: CanonicalUrl,
        link: ExtractedLink,
    ) -> None:
        link_kind = _link_kind(link)
        existing = self.session.scalars(
            select(WebCrawlLink.id)
            .where(WebCrawlLink.from_fetch_id == fetch.id)
            .where(WebCrawlLink.to_url_hash == target.url_hash)
            .where(WebCrawlLink.link_kind == link_kind)
        ).first()
        if existing is not None:
            return
        row = WebCrawlLink(
            tenant_id=corpus.tenant_id,
            corpus_id=corpus.id,
            project_id=corpus.project_id,
            from_url_id=source.id,
            from_fetch_id=fetch.id,
            to_url=target.url,
            normalized_to_url=target.url,
            to_url_hash=target.url_hash,
            link_kind=link_kind,
            anchor_text=_clamp_optional_text(link.anchor_text, MAX_LINK_ANCHOR_TEXT_CHARS),
            rel=_clamp_optional_text(link.rel, MAX_LINK_REL_CHARS),
        )
        self._insert_with_unique_guard(row)

    def _enqueue_discovered_url(
        self,
        *,
        corpus: WebCorpus,
        source: WebCrawlUrl,
        fetch: WebCrawlFetch,
        target: CanonicalUrl,
        link: ExtractedLink,
    ) -> bool:
        existing = self.session.scalars(
            select(WebCrawlUrl)
            .where(WebCrawlUrl.corpus_id == corpus.id)
            .where(WebCrawlUrl.url_hash == target.url_hash)
        ).first()
        if existing is not None:
            existing.metadata_json = merge_lineage_into_metadata(
                existing.metadata_json,
                discovery_lineage_payload(
                    source_metadata=source.metadata_json,
                    source_url_id=source.id,
                    source_fetch_id=fetch.id,
                ),
            )
            self.session.add(existing)
            return False
        scored = score_url_candidate(
            source=source,
            target=target,
            link=link,
            focus_terms=self.config.frontier_quality_terms,
        )
        budget_metadata = frontier_budget_metadata(target.url, target.host)
        adjusted_score, feedback_signals = apply_frontier_feedback(
            score=scored.score,
            source_family=budget_metadata["source_family"],
            page_class=budget_metadata["page_class"],
            feedback=self.config.frontier_feedback,
        )
        if adjusted_score < self.config.min_frontier_score:
            return False
        reasons = list(scored.reasons)
        if feedback_signals:
            reasons.append("frontier_feedback")
        row = WebCrawlUrl(
            tenant_id=corpus.tenant_id,
            corpus_id=corpus.id,
            project_id=corpus.project_id,
            url=target.url,
            canonical_url=target.url,
            url_hash=target.url_hash,
            host=target.host,
            depth=source.depth + 1,
            status="queued",
            priority=max(int(adjusted_score * 100), max(source.priority - 1, 0)),
            frontier_score=adjusted_score,
            source_url_id=source.id,
            source_fetch_id=fetch.id,
            metadata_json=merge_lineage_into_metadata(
                {
                    "frontier": {
                        "score": adjusted_score,
                        "signals": {**scored.signals, **feedback_signals},
                        "reasons": reasons,
                        **budget_metadata,
                    }
                },
                discovery_lineage_payload(
                    source_metadata=source.metadata_json,
                    source_url_id=source.id,
                    source_fetch_id=fetch.id,
                ),
            ),
        )
        return self._insert_with_unique_guard(row)

    def _should_enqueue(self, *, source: WebCrawlUrl, target: CanonicalUrl) -> bool:
        if self.config.max_depth is not None and source.depth + 1 > self.config.max_depth:
            return False
        if self.config.allowed_hosts and target.host not in self.config.allowed_hosts:
            return False
        return not self.config.same_host_only or target.host == source.host

    def _insert_with_unique_guard(self, row: object) -> bool:
        try:
            with self.session.begin_nested():
                self.session.add(row)
        except IntegrityError:
            return False
        except DataError:
            logger.warning("Skipping discovered web-corpus row rejected by database")
            return False
        return True


def _link_kind(link: ExtractedLink) -> str:
    rel = " ".join((link.rel or "").lower().replace("-", "_").split())
    if rel in {"feed_entry", "sitemap_index", "sitemap_url"}:
        return rel
    return "anchor"


def _clamp_optional_text(value: str | None, limit: int) -> str | None:
    if value is None:
        return None
    return value[:limit]


__all__ = ["LinkDiscovery"]
