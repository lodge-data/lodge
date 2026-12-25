"""Robots.txt and host-politeness handling for web-corpus crawls."""

from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from urllib import robotparser

import httpx
from sqlmodel import Session, select

from backend.core.io.http_body import (
    bounded_request_headers,
    iter_bounded_body,
    stream_following_redirects,
)
from backend.models.base import utcnow
from backend.models.web_corpus import WebCorpus, WebCrawlHostPolicy, WebCrawlUrl
from backend.modules.object_storage.base import ObjectStorageBackend
from backend.modules.web_corpus.config import CrawlConfig, request_headers
from backend.modules.web_corpus.url import (
    CanonicalUrl,
    UrlRejected,
    canonicalize_url,
    robots_url_for,
)

logger = logging.getLogger(__name__)

ROBOTS_TTL = timedelta(hours=24)
#: Google reads the first 500 KiB of a robots.txt and ignores the rest; so does Lodge.
ROBOTS_MAX_BYTES = 500 * 1024


@dataclass
class _RobotsState:
    parser: robotparser.RobotFileParser | None
    allowed_by_default: bool


class RobotsPolicy:
    """Caches robots.txt and enforces per-host crawl delays."""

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
        self.config = config
        self._robots_cache: dict[str, _RobotsState] = {}

    def can_fetch(self, *, corpus: WebCorpus, canonical: CanonicalUrl) -> tuple[bool, str]:
        if not self.config.respect_robots:
            return True, "robots_disabled"
        state = self._robots_state(corpus=corpus, canonical=canonical)
        if state.parser is None:
            return state.allowed_by_default, "robots_unavailable"
        allowed = state.parser.can_fetch(self.config.user_agent, canonical.url)
        return allowed, "ok" if allowed else "robots_disallow"

    def host_ready(self, *, corpus: WebCorpus, frontier: WebCrawlUrl, now: datetime) -> bool:
        policy = self.session.scalars(
            select(WebCrawlHostPolicy)
            .where(WebCrawlHostPolicy.corpus_id == corpus.id)
            .where(WebCrawlHostPolicy.host == frontier.host)
        ).first()
        if policy is None or policy.next_fetch_after is None:
            return True
        next_fetch_after = _ensure_aware(policy.next_fetch_after)
        if next_fetch_after <= now:
            return True
        frontier.next_fetch_after = next_fetch_after
        self.session.add(frontier)
        return False

    def mark_fetched(
        self,
        *,
        corpus: WebCorpus,
        canonical: CanonicalUrl,
        fetched_at: datetime,
        status_code: int | None = None,
        headers: dict[str, str] | None = None,
        error_reason: str | None = None,
    ) -> None:
        policy = self._get_host_policy(corpus=corpus, canonical=canonical)
        policy.last_fetch_at = fetched_at
        interval = max(
            policy.min_fetch_interval_seconds,
            self.config.default_min_fetch_interval_seconds,
        )
        backoff_seconds, _ = self._record_host_health(
            policy=policy,
            fetched_at=fetched_at,
            status_code=status_code,
            headers=headers or {},
            error_reason=error_reason,
        )
        interval = max(interval, backoff_seconds)
        if interval > 0:
            policy.next_fetch_after = fetched_at + timedelta(seconds=interval)
        self.session.add(policy)

    def mark_skipped(
        self,
        *,
        corpus: WebCorpus,
        canonical: CanonicalUrl,
        skipped_at: datetime,
        reason: str,
    ) -> None:
        if not self.config.adaptive_host_backoff_enabled:
            return
        skip_kind = _host_skip_kind(reason)
        if skip_kind is None:
            return
        policy = self._get_host_policy(corpus=corpus, canonical=canonical)
        metadata = dict(policy.metadata_json or {})
        skip_health = dict(metadata.get("frontier_skip_health") or {})
        reason_counts = {
            str(key): int(count)
            for key, count in dict(skip_health.get("reason_counts") or {}).items()
        }
        reason_counts[skip_kind] = reason_counts.get(skip_kind, 0) + 1

        previous_kind = skip_health.get("last_skip_kind")
        consecutive_skips = int(skip_health.get("consecutive_skips") or 0) + 1
        consecutive_same_kind = (
            int(skip_health.get("consecutive_same_kind") or 0) + 1
            if previous_kind == skip_kind
            else 1
        )
        threshold = self.config.host_error_backoff_threshold
        backoff_seconds = 0.0
        backoff_reason: str | None = None
        if consecutive_same_kind >= threshold:
            backoff_seconds = self._scaled_host_error_backoff(consecutive_same_kind)
            backoff_reason = f"{skip_kind}_cluster"
            policy.next_fetch_after = skipped_at + timedelta(seconds=backoff_seconds)

        skip_health.update(
            {
                "total_skips": int(skip_health.get("total_skips") or 0) + 1,
                "consecutive_skips": consecutive_skips,
                "consecutive_same_kind": consecutive_same_kind,
                "last_skip_kind": skip_kind,
                "last_skip_reason": reason[:500],
                "last_backoff_seconds": backoff_seconds,
                "last_backoff_reason": backoff_reason,
                "last_updated_at": skipped_at.isoformat(),
                "reason_counts": reason_counts,
            }
        )
        metadata["frontier_skip_health"] = skip_health
        policy.metadata_json = metadata
        self.session.add(policy)

    def sitemap_urls_for_enqueue(
        self,
        *,
        corpus: WebCorpus,
        canonical: CanonicalUrl,
    ) -> tuple[str, ...]:
        """Return robots-declared sitemap URLs once per host for frontier enqueue."""

        policy = self._get_host_policy(corpus=corpus, canonical=canonical)
        metadata = dict(policy.metadata_json or {})
        if metadata.get("sitemap_urls_enqueued_at"):
            return ()
        urls = _string_list(metadata.get("sitemap_urls"))
        if not urls:
            return ()
        filtered = tuple(self._filter_sitemap_urls(canonical=canonical, urls=urls))
        if not filtered:
            return ()
        metadata["sitemap_urls_enqueued_at"] = utcnow().isoformat()
        policy.metadata_json = metadata
        self.session.add(policy)
        return filtered

    def _robots_state(self, *, corpus: WebCorpus, canonical: CanonicalUrl) -> _RobotsState:
        cached = self._robots_cache.get(canonical.host)
        if cached is not None:
            return cached
        policy = self._get_host_policy(corpus=corpus, canonical=canonical)
        if policy.robots_fetched_at and policy.robots_blob_key:
            fetched_at = _ensure_aware(policy.robots_fetched_at)
            if utcnow() - fetched_at < ROBOTS_TTL:
                try:
                    robots_text = self.storage.get(policy.robots_blob_key).decode(
                        "utf-8", errors="replace"
                    )
                    state = _parse_robots(robots_text, allowed_by_default=policy.allowed_by_default)
                    self._robots_cache[canonical.host] = state
                    return state
                except Exception:
                    logger.warning("failed to read cached robots.txt for %s", canonical.host)

        robots_url = robots_url_for(canonical)
        policy.robots_url = robots_url
        try:
            status_code, fetched_text = self._fetch_robots(robots_url)
            policy.robots_status_code = status_code
            policy.robots_fetched_at = utcnow()
            if status_code == 404:
                policy.allowed_by_default = True
                state = _RobotsState(parser=None, allowed_by_default=True)
            elif fetched_text is not None:
                state = self._store_successful_robots(corpus, canonical, policy, fetched_text)
            else:
                policy.allowed_by_default = not self.config.strict_robots
                state = _RobotsState(parser=None, allowed_by_default=policy.allowed_by_default)
        except (httpx.HTTPError, httpx.InvalidURL) as exc:
            policy.robots_fetched_at = utcnow()
            policy.failure_count += 1
            policy.allowed_by_default = not self.config.strict_robots
            policy.metadata_json = {
                **(policy.metadata_json or {}),
                "robots_error": str(exc)[:500],
            }
            state = _RobotsState(parser=None, allowed_by_default=policy.allowed_by_default)
        self.session.add(policy)
        self.session.flush()
        self._robots_cache[canonical.host] = state
        return state

    def _fetch_robots(self, robots_url: str) -> tuple[int, str | None]:
        """The status of ``robots_url`` and, for a success, its text.

        The body is decoded within ``ROBOTS_MAX_BYTES`` and anything past it
        is dropped, as Google does, so a large robots.txt is still obeyed for
        the rules it starts with. Redirects are followed with each 3xx closed
        unread, so a compressed redirect body is never decoded.
        """
        with stream_following_redirects(
            self.client,
            "GET",
            robots_url,
            headers=bounded_request_headers(request_headers(self.config)),
            timeout=self.config.request_timeout_seconds,
        ) as response:
            if not response.is_success:
                return response.status_code, None
            body = b"".join(iter_bounded_body(response, ROBOTS_MAX_BYTES))[:ROBOTS_MAX_BYTES]
            return response.status_code, body.decode(response.encoding or "utf-8", errors="replace")

    def _store_successful_robots(
        self,
        corpus: WebCorpus,
        canonical: CanonicalUrl,
        policy: WebCrawlHostPolicy,
        robots_text: str,
    ) -> _RobotsState:
        robots_key = _robots_blob_key(corpus, canonical.host)
        self.storage.put(
            robots_key,
            robots_text.encode("utf-8", errors="replace"),
            content_type="text/plain; charset=utf-8",
        )
        policy.robots_blob_key = robots_key
        policy.allowed_by_default = True
        sitemap_urls = _extract_sitemap_urls(robots_text)
        if sitemap_urls:
            policy.metadata_json = {
                **(policy.metadata_json or {}),
                "sitemap_urls": sitemap_urls,
                "sitemap_url_count": len(sitemap_urls),
            }
        state = _parse_robots(robots_text, allowed_by_default=True)
        if state.parser is not None:
            delay = state.parser.crawl_delay(self.config.user_agent)
            if delay is not None:
                policy.crawl_delay_seconds = float(delay)
                policy.min_fetch_interval_seconds = max(
                    policy.min_fetch_interval_seconds,
                    float(delay),
                )
        return state

    def _get_host_policy(self, *, corpus: WebCorpus, canonical: CanonicalUrl) -> WebCrawlHostPolicy:
        policy = self.session.scalars(
            select(WebCrawlHostPolicy)
            .where(WebCrawlHostPolicy.corpus_id == corpus.id)
            .where(WebCrawlHostPolicy.host == canonical.host)
        ).first()
        if policy is not None:
            return policy
        policy = WebCrawlHostPolicy(
            tenant_id=corpus.tenant_id,
            corpus_id=corpus.id,
            project_id=corpus.project_id,
            host=canonical.host,
            min_fetch_interval_seconds=self.config.default_min_fetch_interval_seconds,
        )
        self.session.add(policy)
        self.session.flush()
        return policy

    def _filter_sitemap_urls(self, *, canonical: CanonicalUrl, urls: list[str]) -> list[str]:
        filtered: list[str] = []
        seen: set[str] = set()
        for url in urls:
            try:
                sitemap = canonicalize_url(url)
            except UrlRejected:
                continue
            if self.config.allowed_hosts and sitemap.host not in self.config.allowed_hosts:
                continue
            if self.config.same_host_only and sitemap.host != canonical.host:
                continue
            if sitemap.url_hash in seen:
                continue
            seen.add(sitemap.url_hash)
            filtered.append(sitemap.url)
        return filtered

    def _record_host_health(
        self,
        *,
        policy: WebCrawlHostPolicy,
        fetched_at: datetime,
        status_code: int | None,
        headers: dict[str, str],
        error_reason: str | None,
    ) -> tuple[float, str | None]:
        metadata = dict(policy.metadata_json or {})
        health = dict(metadata.get("host_health") or {})
        status_counts = {
            str(code): int(count)
            for code, count in dict(health.get("status_code_counts") or {}).items()
        }
        status_key = str(status_code) if status_code is not None else "network_error"
        status_counts[status_key] = status_counts.get(status_key, 0) + 1

        total_fetches = int(health.get("total_fetches") or 0) + 1
        is_success = status_code is not None and 200 <= status_code < 400
        success_fetches = int(health.get("success_fetches") or 0) + (1 if is_success else 0)
        failed_fetches = total_fetches - success_fetches
        consecutive_failures = 0 if is_success else int(health.get("consecutive_failures") or 0) + 1
        consecutive_rate_limits = (
            int(health.get("consecutive_rate_limits") or 0) + 1 if status_code == 429 else 0
        )
        consecutive_forbidden = (
            int(health.get("consecutive_forbidden") or 0) + 1 if status_code == 403 else 0
        )
        consecutive_not_found = (
            int(health.get("consecutive_not_found") or 0) + 1 if status_code in {404, 410} else 0
        )

        backoff_seconds, backoff_reason = self._host_backoff_seconds(
            fetched_at=fetched_at,
            status_code=status_code,
            headers=headers,
            consecutive_failures=consecutive_failures,
            consecutive_rate_limits=consecutive_rate_limits,
            consecutive_forbidden=consecutive_forbidden,
            consecutive_not_found=consecutive_not_found,
        )

        health.update(
            {
                "total_fetches": total_fetches,
                "success_fetches": success_fetches,
                "failed_fetches": failed_fetches,
                "consecutive_failures": consecutive_failures,
                "consecutive_rate_limits": consecutive_rate_limits,
                "consecutive_forbidden": consecutive_forbidden,
                "consecutive_not_found": consecutive_not_found,
                "status_code_counts": status_counts,
                "last_status_code": status_code,
                "last_error_reason": error_reason,
                "last_backoff_seconds": backoff_seconds,
                "last_backoff_reason": backoff_reason,
                "last_updated_at": fetched_at.isoformat(),
            }
        )
        metadata["host_health"] = health
        policy.metadata_json = metadata
        return backoff_seconds, backoff_reason

    def _host_backoff_seconds(
        self,
        *,
        fetched_at: datetime,
        status_code: int | None,
        headers: dict[str, str],
        consecutive_failures: int,
        consecutive_rate_limits: int,
        consecutive_forbidden: int,
        consecutive_not_found: int,
    ) -> tuple[float, str | None]:
        if not self.config.adaptive_host_backoff_enabled:
            return 0.0, None
        if status_code == 429:
            retry_after = _retry_after_seconds(
                _header_value(headers, "retry-after"),
                fetched_at=fetched_at,
            )
            return max(self.config.host_rate_limit_backoff_seconds, retry_after), "rate_limited"
        if consecutive_failures < self.config.host_error_backoff_threshold:
            return 0.0, None
        if consecutive_forbidden >= self.config.host_error_backoff_threshold:
            return self._scaled_host_error_backoff(consecutive_forbidden), "forbidden_cluster"
        if consecutive_not_found >= self.config.host_error_backoff_threshold:
            return self._scaled_host_error_backoff(consecutive_not_found), "not_found_cluster"
        if status_code is None or status_code >= 500:
            return self._scaled_host_error_backoff(consecutive_failures), "transient_error_cluster"
        return 0.0, None

    def _scaled_host_error_backoff(self, consecutive_count: int) -> float:
        threshold = self.config.host_error_backoff_threshold
        exponent = max(0, consecutive_count - threshold)
        seconds = self.config.host_error_backoff_seconds * (2**exponent)
        return min(self.config.host_error_backoff_max_seconds, seconds)


def _robots_blob_key(corpus: WebCorpus, host: str) -> str:
    host_hash = hashlib.sha256(host.encode("utf-8")).hexdigest()
    return f"web-corpus/{corpus.project_id}/{corpus.id}/robots/{host_hash}.txt"


def _parse_robots(robots_text: str, *, allowed_by_default: bool) -> _RobotsState:
    parser = robotparser.RobotFileParser()
    parser.parse(robots_text.splitlines())
    return _RobotsState(parser=parser, allowed_by_default=allowed_by_default)


def _host_skip_kind(reason: str) -> str | None:
    if reason in {"robots_disallow", "robots_unavailable"}:
        return reason
    if reason.startswith("public_network_"):
        return "public_target_rejected"
    return None


def _extract_sitemap_urls(robots_text: str) -> list[str]:
    urls: list[str] = []
    seen: set[str] = set()
    for line in robots_text.splitlines():
        key, separator, value = line.partition(":")
        if not separator or key.strip().lower() != "sitemap":
            continue
        url = value.strip()
        if not url or url in seen:
            continue
        seen.add(url)
        urls.append(url)
    return urls


def _string_list(value: object) -> list[str]:
    if not isinstance(value, list | tuple):
        return []
    return [str(item).strip() for item in value if str(item).strip()]


def _ensure_aware(value: datetime) -> datetime:
    if value.tzinfo is not None:
        return value
    return value.replace(tzinfo=timezone.utc)


def _retry_after_seconds(value: str | None, *, fetched_at: datetime) -> float:
    if value is None:
        return 0.0
    stripped = value.strip()
    if not stripped:
        return 0.0
    try:
        return max(0.0, float(stripped))
    except ValueError:
        pass
    try:
        retry_at = parsedate_to_datetime(stripped)
    except (TypeError, ValueError):
        return 0.0
    retry_at = _ensure_aware(retry_at)
    return max(0.0, (retry_at - _ensure_aware(fetched_at)).total_seconds())


def _header_value(headers: dict[str, str], name: str) -> str | None:
    expected = name.lower()
    for key, value in headers.items():
        if key.lower() == expected:
            return value
    return None
