"""MVP crawler for the private web corpus lake."""

from __future__ import annotations

import hashlib
import time
import uuid
from typing import Any

import httpx
from sqlmodel import Session

from backend.models.base import utcnow
from backend.models.web_corpus import (
    WebCorpus,
    WebCrawlFetch,
    WebCrawlRun,
    WebCrawlUrl,
)
from backend.modules.object_storage.base import ObjectStorageBackend
from backend.modules.web_corpus.config import (
    CrawlConfig,
    CrawlResult,
    crawl_config_to_json,
)
from backend.modules.web_corpus.discovery import LinkDiscovery
from backend.modules.web_corpus.extraction_store import persist_extraction
from backend.modules.web_corpus.fetch_content import (
    fetch_blob_key,
    safe_headers,
)
from backend.modules.web_corpus.fetch_http import fetch_with_size_limit
from backend.modules.web_corpus.frontier import next_frontier_batch
from backend.modules.web_corpus.robots import RobotsPolicy
from backend.modules.web_corpus.service import enqueue_seed_urls
from backend.modules.web_corpus.url import (
    CanonicalUrl,
    UrlRejected,
    canonicalize_url,
)
from backend.modules.web_corpus.url_safety import public_fetch_target_allowed


class WebCrawler:
    """Stateful single-process crawler used by the MVP CLI and tests."""

    def __init__(
        self,
        *,
        session: Session,
        storage: ObjectStorageBackend,
        client: httpx.Client,
        config: CrawlConfig,
    ) -> None:
        self.session = session
        self.storage = storage
        self.client = client
        self.config = config.normalized()
        self.discovery = LinkDiscovery(session=session, config=self.config)
        self.robots = RobotsPolicy(
            session=session,
            storage=storage,
            client=client,
            config=self.config,
        )

    def run(
        self,
        *,
        corpus_id: uuid.UUID,
        seed_urls: list[str | dict[str, Any]] | None = None,
    ) -> CrawlResult:
        corpus = self.session.get(WebCorpus, corpus_id)
        if corpus is None:
            raise ValueError(f"web corpus {corpus_id} does not exist")
        if corpus.archived_at is not None:
            raise ValueError(f"web corpus {corpus_id} is archived")

        seed_count = 0
        queued_count = 0
        if seed_urls:
            seed_count, queued_count = enqueue_seed_urls(
                self.session,
                corpus=corpus,
                seed_urls=seed_urls,
            )

        run = WebCrawlRun(
            tenant_id=corpus.tenant_id,
            corpus_id=corpus.id,
            project_id=corpus.project_id,
            status="running",
            seed_count=seed_count,
            queued_count=queued_count,
            max_pages=self.config.max_pages,
            max_depth=self.config.max_depth,
            config_json=crawl_config_to_json(self.config),
        )
        self.session.add(run)
        self.session.commit()

        try:
            self._drain_frontier(corpus=corpus, run=run)
        except Exception as exc:
            run.status = "failed"
            run.error_text = str(exc)[:2000]
            run.completed_at = utcnow()
            self.session.add(run)
            self.session.commit()
            raise

        run.status = "completed"
        run.completed_at = utcnow()
        self.session.add(run)
        self.session.commit()
        return CrawlResult(
            run_id=run.id,
            fetched_count=run.fetched_count,
            failed_count=run.failed_count,
            skipped_count=run.skipped_count,
            discovered_count=run.discovered_count,
            queued_count=run.queued_count,
        )

    def _drain_frontier(self, *, corpus: WebCorpus, run: WebCrawlRun) -> None:
        processed = 0
        while processed < self.config.max_pages:
            frontier_batch = next_frontier_batch(
                session=self.session,
                corpus=corpus,
                config=self.config,
                robots=self.robots,
                limit=self.config.max_pages - processed,
            )
            if not frontier_batch:
                break
            for frontier in frontier_batch:
                if not self.robots.host_ready(corpus=corpus, frontier=frontier, now=utcnow()):
                    self.session.commit()
                    continue
                processed += 1
                self._process_frontier_url(corpus=corpus, run=run, frontier=frontier)
                self.session.commit()
                if processed >= self.config.max_pages:
                    break

    def _process_frontier_url(
        self,
        *,
        corpus: WebCorpus,
        run: WebCrawlRun,
        frontier: WebCrawlUrl,
    ) -> None:
        frontier.status = "fetching"
        frontier.attempt_count += 1
        self.session.add(frontier)
        self.session.flush()

        try:
            canonical = canonicalize_url(frontier.canonical_url)
        except UrlRejected as exc:
            self._skip_frontier(corpus, run, frontier, reason=str(exc))
            return

        if self.config.allowed_hosts and canonical.host not in self.config.allowed_hosts:
            self._skip_frontier(corpus, run, frontier, reason="host_not_allowed")
            return

        public_allowed, public_reason = self._public_target_allowed(canonical)
        if not public_allowed:
            self._skip_frontier(corpus, run, frontier, reason=public_reason)
            return

        allowed, reason = self.robots.can_fetch(corpus=corpus, canonical=canonical)
        if not allowed:
            self._skip_frontier(corpus, run, frontier, reason=reason)
            return
        self._enqueue_robots_sitemaps(corpus=corpus, run=run, canonical=canonical)

        started = time.monotonic()
        try:
            fetched = fetch_with_size_limit(
                client=self.client,
                url=canonical.url,
                config=self.config,
            )
            response = fetched.response
            content = fetched.content
            duration_ms = int((time.monotonic() - started) * 1000)
            if fetched.too_large is not None:
                self._record_failed_fetch(
                    corpus=corpus,
                    run=run,
                    frontier=frontier,
                    requested_url=canonical.url,
                    duration_ms=duration_ms,
                    error_text=(
                        f"response exceeded max_response_bytes "
                        f"({fetched.too_large.bytes_seen} > {self.config.max_response_bytes})"
                    ),
                    status_code=fetched.too_large.status_code,
                    reason="response_too_large",
                    headers=safe_headers(fetched.too_large.headers),
                )
                return
            self._record_response(
                corpus=corpus,
                run=run,
                frontier=frontier,
                requested=canonical,
                response=response,
                content=content,
                duration_ms=duration_ms,
            )
        except (httpx.HTTPError, httpx.InvalidURL) as exc:
            duration_ms = int((time.monotonic() - started) * 1000)
            self._record_failed_fetch(
                corpus=corpus,
                run=run,
                frontier=frontier,
                requested_url=canonical.url,
                duration_ms=duration_ms,
                error_text=str(exc),
                reason=type(exc).__name__,
            )

    def _record_response(
        self,
        *,
        corpus: WebCorpus,
        run: WebCrawlRun,
        frontier: WebCrawlUrl,
        requested: CanonicalUrl,
        response: httpx.Response,
        content: bytes,
        duration_ms: int,
    ) -> None:
        try:
            final = canonicalize_url(str(response.url))
        except UrlRejected:
            final = requested
        content_type = response.headers.get("content-type")
        content_hash = hashlib.sha256(content).hexdigest()
        fetched_at = utcnow()

        fetch = WebCrawlFetch(
            tenant_id=corpus.tenant_id,
            corpus_id=corpus.id,
            project_id=corpus.project_id,
            run_id=run.id,
            url_id=frontier.id,
            requested_url=requested.url,
            final_url=final.url,
            final_url_hash=final.url_hash,
            status="success" if response.is_success else "failed",
            status_code=response.status_code,
            reason=response.reason_phrase,
            fetched_at=fetched_at,
            duration_ms=duration_ms,
            content_type=content_type,
            content_length=len(content),
            content_hash=content_hash,
            headers_json=safe_headers(response.headers),
        )
        raw_key = fetch_blob_key(corpus, fetch, "raw.bin")
        self.storage.put(raw_key, content, content_type=content_type or "application/octet-stream")
        fetch.raw_blob_key = raw_key

        stored = persist_extraction(
            storage=self.storage,
            corpus=corpus,
            fetch=fetch,
            content=content,
            content_type=content_type,
            source_url=final.url,
            focus_terms=self.config.frontier_quality_terms,
        )
        extracted = stored.page if stored is not None else None

        self.session.add(fetch)
        self.session.flush()

        discovered = 0
        enqueued = 0
        if extracted is not None and extracted.links:
            discovered, enqueued = self.discovery.persist_and_enqueue_links(
                corpus=corpus,
                source=frontier,
                fetch=fetch,
                base_url=final.url,
                extracted=extracted,
            )
            fetch.discovered_link_count = discovered
            self.session.add(fetch)

        frontier.status = "fetched" if response.is_success else "failed"
        frontier.last_fetch_at = fetched_at
        frontier.last_fetch_id = fetch.id
        frontier.last_status_code = response.status_code
        frontier.content_hash = content_hash
        frontier.quality_score = fetch.quality_score
        frontier.last_error = None if response.is_success else response.reason_phrase
        if not response.is_success:
            frontier.failure_count += 1
        self.session.add(frontier)

        self.robots.mark_fetched(
            corpus=corpus,
            canonical=requested,
            fetched_at=fetched_at,
            status_code=response.status_code,
            headers=safe_headers(response.headers),
            error_reason=None if response.is_success else response.reason_phrase,
        )
        if response.is_success:
            run.fetched_count += 1
        else:
            run.failed_count += 1
        run.discovered_count += discovered
        run.queued_count += enqueued
        self.session.add(run)

    def _record_failed_fetch(
        self,
        *,
        corpus: WebCorpus,
        run: WebCrawlRun,
        frontier: WebCrawlUrl,
        requested_url: str,
        duration_ms: int,
        error_text: str,
        reason: str,
        status_code: int | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        fetch = WebCrawlFetch(
            tenant_id=corpus.tenant_id,
            corpus_id=corpus.id,
            project_id=corpus.project_id,
            run_id=run.id,
            url_id=frontier.id,
            requested_url=requested_url,
            final_url=requested_url,
            final_url_hash=frontier.url_hash,
            status="failed",
            status_code=status_code,
            reason=reason,
            duration_ms=duration_ms,
            error_text=error_text[:2000],
            headers_json=headers or {},
        )
        self.session.add(fetch)
        self.session.flush()
        failed_at = utcnow()
        frontier.status = "failed"
        frontier.last_fetch_at = failed_at
        frontier.last_fetch_id = fetch.id
        frontier.last_status_code = status_code
        frontier.failure_count += 1
        frontier.last_error = error_text[:2000]
        self.session.add(frontier)
        try:
            canonical = canonicalize_url(requested_url)
            self.robots.mark_fetched(
                corpus=corpus,
                canonical=canonical,
                fetched_at=failed_at,
                status_code=status_code,
                headers=headers or {},
                error_reason=reason,
            )
        except UrlRejected:
            pass
        run.failed_count += 1
        self.session.add(run)

    def _skip_frontier(
        self,
        corpus: WebCorpus,
        run: WebCrawlRun,
        frontier: WebCrawlUrl,
        *,
        reason: str,
    ) -> None:
        skipped_at = utcnow()
        frontier.status = "skipped"
        frontier.last_error = reason[:2000]
        self.session.add(frontier)
        try:
            canonical = canonicalize_url(frontier.canonical_url)
            self.robots.mark_skipped(
                corpus=corpus,
                canonical=canonical,
                skipped_at=skipped_at,
                reason=reason,
            )
        except UrlRejected:
            pass
        run.skipped_count += 1
        self.session.add(run)

    def _enqueue_robots_sitemaps(
        self,
        *,
        corpus: WebCorpus,
        run: WebCrawlRun,
        canonical: CanonicalUrl,
    ) -> None:
        sitemap_urls = self.robots.sitemap_urls_for_enqueue(corpus=corpus, canonical=canonical)
        if not sitemap_urls:
            return
        _, queued_count = enqueue_seed_urls(
            self.session,
            corpus=corpus,
            seed_urls=sitemap_urls,
            seed_kind="robots_sitemap",
        )
        run.queued_count += queued_count
        self.session.add(run)

    def _public_target_allowed(self, canonical: CanonicalUrl) -> tuple[bool, str]:
        if not self.config.enforce_public_network_targets:
            return True, "public_network_check_disabled"
        return public_fetch_target_allowed(canonical)
