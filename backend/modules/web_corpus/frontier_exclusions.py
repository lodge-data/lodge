"""Data-defined frontier exclusion checks for web corpus crawls."""

from __future__ import annotations

import re
from urllib.parse import parse_qsl, urlsplit

from backend.modules.web_corpus.config import CrawlConfig
from backend.modules.web_corpus.frontier_classification import source_family_for_host
from backend.modules.web_corpus.url import CanonicalUrl


def frontier_exclusion_reason(
    *,
    config: CrawlConfig,
    target: CanonicalUrl,
    source_host: str | None = None,
    score: float | None = None,
) -> str | None:
    if target.host in config.blocked_hosts:
        return "blocked_host"

    source_family = source_family_for_host(target.host)
    if source_family in config.blocked_source_families:
        return "blocked_source_family"

    lowered_url = target.url.lower()
    for term in config.blocked_url_terms:
        if term and term in lowered_url:
            return "blocked_url_term"

    for pattern in config.blocked_url_patterns:
        if pattern and re.search(pattern, lowered_url):
            return "blocked_url_pattern"

    if config.same_host_only and source_host and source_host != target.host:
        return "external_host_disallowed"

    if config.blocked_query_keys:
        query_keys = {key.lower() for key, _ in parse_qsl(urlsplit(target.url).query)}
        if query_keys.intersection(config.blocked_query_keys):
            return "blocked_query_key"

    if (
        source_host
        and source_host != target.host
        and score is not None
        and score < config.external_host_min_frontier_score
    ):
        return "external_host_below_min_score"

    return None


__all__ = ["frontier_exclusion_reason"]
