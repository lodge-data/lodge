"""Shared runtime support for in-process Firecrawl agent tools."""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from typing import Any

import httpx

from backend.core.connectors.sources.firecrawl import FIRECRAWL_DEFAULT_BASE_URL
from backend.core.connectors.sources.firecrawl.config import (
    _DEFAULT_FORMATS,
    _DEFAULT_MAP_LIMIT,
    _DEFAULT_SEARCH_COUNTRY,
    _DEFAULT_SEARCH_LANG,
    _DEFAULT_SEARCH_LIMIT,
    _DEFAULT_TIMEOUT_SECONDS,
    _USER_AGENT,
    firecrawl_http_timeout,
)

logger = logging.getLogger(__name__)


def firecrawl_base_url() -> str:
    return FIRECRAWL_DEFAULT_BASE_URL


def firecrawl_api_key() -> str:
    return (os.getenv("LODGE_FIRECRAWL_API_KEY") or "").strip()


@dataclass
class AgentFirecrawlSource:
    """The connector-compatible state needed by Firecrawl request helpers."""

    _base_url: str
    _api_key: str
    _formats: tuple[str, ...] = _DEFAULT_FORMATS
    _only_main_content: bool = True
    _search_limit: int = _DEFAULT_SEARCH_LIMIT
    _search_lang: str = _DEFAULT_SEARCH_LANG
    _search_country: str = _DEFAULT_SEARCH_COUNTRY
    _scrape_search_results: bool = False
    _map_limit: int = _DEFAULT_MAP_LIMIT
    _map_include_subdomains: bool = False
    _map_search: str | None = None
    _timeout_seconds: int = _DEFAULT_TIMEOUT_SECONDS

    def _auth_headers(self) -> dict[str, str]:
        headers = {"User-Agent": _USER_AGENT, "Content-Type": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        return headers

    @classmethod
    def build(cls, **overrides: Any) -> AgentFirecrawlSource:
        return cls(
            _base_url=firecrawl_base_url(),
            _api_key=firecrawl_api_key(),
            **overrides,
        )

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            timeout=firecrawl_http_timeout(self._timeout_seconds),
            headers=self._auth_headers(),
        )


def unreachable_error(exc: Exception) -> dict[str, Any]:
    """Return a safe, agent-readable connectivity failure."""

    logger.warning("Firecrawl unreachable at %s: %s", firecrawl_base_url(), exc)
    return {
        "status": "unavailable",
        "error": (
            "Web crawling is currently unavailable (the crawler could not be "
            "reached). Do not retry repeatedly; report that it is unavailable."
        ),
    }
