"""Configuration primitives for private web-corpus crawl runs."""

from __future__ import annotations

import uuid
from dataclasses import asdict, dataclass, field, replace

from backend.modules.web_corpus.frontier_feedback import FrontierFeedback
from backend.modules.web_corpus.url import UrlRejected, canonicalize_url

DEFAULT_USER_AGENT = "LodgeWebCorpusBot/0.1 (+https://joinlodge.com)"


@dataclass(frozen=True)
class CrawlConfig:
    """Controls one bounded crawl run."""

    max_pages: int = 100
    max_depth: int | None = None
    request_timeout_seconds: float = 20.0
    max_response_bytes: int = 5_000_000
    max_links_per_page: int = 2_000
    frontier_candidate_batch_size: int = 500
    frontier_max_requests_per_host_batch: int = 5
    frontier_max_requests_per_source_family_batch: int = 20
    frontier_page_class_batch_limits: dict[str, int] = field(
        default_factory=lambda: {
            "archive_listing": 2,
            "listing": 10,
            "media": 5,
            "sitemap": 3,
            "utility": 3,
        }
    )
    min_frontier_score: float = 0.0
    frontier_quality_terms: tuple[str, ...] = ()
    blocked_hosts: tuple[str, ...] = ()
    blocked_source_families: tuple[str, ...] = ()
    blocked_url_terms: tuple[str, ...] = ()
    blocked_url_patterns: tuple[str, ...] = ()
    blocked_query_keys: tuple[str, ...] = ()
    external_host_min_frontier_score: float = 0.0
    frontier_feedback: FrontierFeedback | None = None
    min_sync_quality_score: float = 0.35
    same_host_only: bool = True
    allowed_hosts: tuple[str, ...] = ()
    enforce_public_network_targets: bool = True
    respect_robots: bool = True
    strict_robots: bool = True
    user_agent: str = DEFAULT_USER_AGENT
    default_min_fetch_interval_seconds: float = 0.0
    adaptive_host_backoff_enabled: bool = True
    host_rate_limit_backoff_seconds: float = 900.0
    host_error_backoff_threshold: int = 3
    host_error_backoff_seconds: float = 600.0
    host_error_backoff_max_seconds: float = 7_200.0
    extra_headers: dict[str, str] = field(default_factory=dict)

    def normalized(self) -> "CrawlConfig":
        if self.max_pages < 1:
            raise ValueError("max_pages must be >= 1")
        if self.max_depth is not None and self.max_depth < 0:
            raise ValueError("max_depth must be >= 0")
        if self.request_timeout_seconds <= 0:
            raise ValueError("request_timeout_seconds must be positive")
        if self.max_response_bytes < 1024:
            raise ValueError("max_response_bytes must be at least 1024 bytes")
        if self.max_links_per_page < 0:
            raise ValueError("max_links_per_page must be >= 0")
        if self.frontier_candidate_batch_size < 1:
            raise ValueError("frontier_candidate_batch_size must be >= 1")
        if self.frontier_max_requests_per_host_batch < 1:
            raise ValueError("frontier_max_requests_per_host_batch must be >= 1")
        if self.frontier_max_requests_per_source_family_batch < 1:
            raise ValueError("frontier_max_requests_per_source_family_batch must be >= 1")
        page_class_limits = {
            str(page_class).strip().lower(): int(limit)
            for page_class, limit in self.frontier_page_class_batch_limits.items()
            if str(page_class).strip()
        }
        if any(limit < 1 for limit in page_class_limits.values()):
            raise ValueError("frontier_page_class_batch_limits values must be >= 1")
        if not 0 <= self.min_frontier_score <= 1:
            raise ValueError("min_frontier_score must be between 0 and 1")
        if not 0 <= self.external_host_min_frontier_score <= 1:
            raise ValueError(
                "external_host_min_frontier_score must be between 0 and 1"
            )
        if not 0 <= self.min_sync_quality_score <= 1:
            raise ValueError("min_sync_quality_score must be between 0 and 1")
        if self.default_min_fetch_interval_seconds < 0:
            raise ValueError("default_min_fetch_interval_seconds must be >= 0")
        if self.host_rate_limit_backoff_seconds < 0:
            raise ValueError("host_rate_limit_backoff_seconds must be >= 0")
        if self.host_error_backoff_threshold < 1:
            raise ValueError("host_error_backoff_threshold must be >= 1")
        if self.host_error_backoff_seconds < 0:
            raise ValueError("host_error_backoff_seconds must be >= 0")
        if self.host_error_backoff_max_seconds < self.host_error_backoff_seconds:
            raise ValueError(
                "host_error_backoff_max_seconds must be >= host_error_backoff_seconds"
            )
        allowed_hosts = tuple(
            sorted(
                {
                    normalized
                    for raw_host in self.allowed_hosts
                    if (normalized := _normalize_allowed_host(raw_host)) is not None
                }
            )
        )
        quality_terms = tuple(
            sorted(
                {
                    " ".join(term.lower().split())
                    for term in self.frontier_quality_terms
                    if term.strip()
                }
            )
        )
        blocked_hosts = tuple(
            sorted(
                {
                    normalized
                    for raw_host in self.blocked_hosts
                    if (normalized := _normalize_allowed_host(raw_host)) is not None
                }
            )
        )
        blocked_source_families = _normalize_text_tuple(self.blocked_source_families)
        blocked_url_terms = _normalize_text_tuple(self.blocked_url_terms)
        blocked_url_patterns = tuple(
            pattern.strip() for pattern in self.blocked_url_patterns if pattern.strip()
        )
        blocked_query_keys = _normalize_text_tuple(self.blocked_query_keys)
        return replace(
            self,
            allowed_hosts=allowed_hosts,
            frontier_quality_terms=quality_terms,
            blocked_hosts=blocked_hosts,
            blocked_source_families=blocked_source_families,
            blocked_url_terms=blocked_url_terms,
            blocked_url_patterns=blocked_url_patterns,
            blocked_query_keys=blocked_query_keys,
            frontier_page_class_batch_limits=page_class_limits,
        )


@dataclass(frozen=True)
class CrawlResult:
    run_id: uuid.UUID
    fetched_count: int
    failed_count: int
    skipped_count: int
    discovered_count: int
    queued_count: int


def crawl_config_to_json(config: CrawlConfig) -> dict[str, object]:
    payload = asdict(config)
    payload["allowed_hosts"] = list(config.allowed_hosts)
    payload["blocked_hosts"] = list(config.blocked_hosts)
    payload["blocked_source_families"] = list(config.blocked_source_families)
    payload["blocked_url_terms"] = list(config.blocked_url_terms)
    payload["blocked_url_patterns"] = list(config.blocked_url_patterns)
    payload["blocked_query_keys"] = list(config.blocked_query_keys)
    return payload


def request_headers(config: CrawlConfig) -> dict[str, str]:
    return {
        "User-Agent": config.user_agent,
        "Accept": (
            "text/html,application/xhtml+xml,application/rss+xml,application/atom+xml,"
            "application/feed+json,application/xml,text/xml,text/plain;q=0.9,*/*;q=0.5"
        ),
        **config.extra_headers,
    }


def _normalize_allowed_host(raw_host: str) -> str | None:
    candidate = raw_host.strip().lower()
    if not candidate:
        return None
    if "://" not in candidate:
        candidate = candidate.split("/", 1)[0]
        candidate = f"http://{candidate}"
    try:
        return canonicalize_url(candidate).host
    except UrlRejected as exc:
        raise ValueError(f"invalid allowed host {raw_host!r}: {exc}") from exc


def _normalize_text_tuple(values: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(sorted({" ".join(value.lower().split()) for value in values if value.strip()}))
