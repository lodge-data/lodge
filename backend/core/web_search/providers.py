"""Free discovery providers used by agents and managed pipelines.

DDGS is the zero-configuration default. SearXNG is an operator-managed
alternative reached through one fixed system URL; callers may select the
provider but may never supply an arbitrary endpoint.

Every searcher accepts an optional ``recency`` (one of
:data:`WEB_SEARCH_RECENCY`) that limits results to that publication window.
"""

from __future__ import annotations

import ipaddress
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import timedelta
from typing import Any
from urllib.parse import urlsplit

import httpx
from bs4 import BeautifulSoup
from ddgs import DDGS
from ddgs.exceptions import TimeoutException as DDGSTimeoutException

from backend.modules.metering.operation import provider_operation

WEB_SEARCH_PROVIDERS = frozenset({"ddgs", "searxng"})
DEFAULT_WEB_SEARCH_PROVIDER = "ddgs"
DEFAULT_SEARCH_REGION = "us-en"
DEFAULT_SEARCH_SAFESEARCH = "moderate"
DEFAULT_SEARCH_TIMEOUT_SECONDS = 15
MAX_WEB_SEARCH_RESULTS = 15
WEB_SEARCH_RECENCY_WINDOW = {
    "day": timedelta(days=1),
    "week": timedelta(days=7),
    "month": timedelta(days=30),
    "year": timedelta(days=365),
}
WEB_SEARCH_RECENCY = tuple(WEB_SEARCH_RECENCY_WINDOW)
# One identity for every request Lodge research makes to a public host, so a
# site operator can recognize and contact it.
RESEARCH_USER_AGENT = "Mozilla/5.0 (compatible; LodgeResearch/1.0; +https://lodgeplatform.com)"
# DDGS's "auto" backend always queries Wikipedia and Grokipedia first (their
# engine priority is highest), which fills business and news queries with
# encyclopedia pages and waits on engines that refuse datacenter traffic. Name
# the general web engines instead. Engines that block a host fail fast, and
# DDGS uses one engine per upstream provider, so Bing-backed Yahoo, Bing and
# DuckDuckGo count once.
_DDGS_WEB_BACKENDS = "yahoo,bing,yandex,brave,mojeek,duckduckgo,google"
_DDGS_TIMELIMIT = {"day": "d", "week": "w", "month": "m", "year": "y"}
# Engines fail intermittently from cloud hosts; a second round usually lands.
# A round that timed out is not repeated: that would double the wait.
_DDGS_ATTEMPTS = 2
_BLOCKED_SERVICE_HOSTNAMES = frozenset(
    {
        "metadata",
        "metadata.gce",
        "metadata.google.internal",
    }
)
_BLOCKED_SERVICE_IPS = frozenset({"169.254.169.254", "fd00:ec2::254"})


class WebSearchProviderError(Exception):
    """A configured web-search provider could not complete the request."""


class WebSearchConfigurationError(WebSearchProviderError):
    """A web-search provider is missing or has invalid operator configuration."""


@dataclass(frozen=True)
class WebSearchResult:
    title: str | None
    url: str | None
    snippet: str | None
    source_engine: str | None = None
    published_at: str | None = None
    publisher: str | None = None


def normalize_web_search_provider(value: Any) -> str:
    provider = str(value or DEFAULT_WEB_SEARCH_PROVIDER).strip().lower()
    if provider not in WEB_SEARCH_PROVIDERS:
        choices = ", ".join(sorted(WEB_SEARCH_PROVIDERS))
        raise WebSearchConfigurationError(
            f"unsupported web search provider {provider!r}; expected one of: {choices}"
        )
    return provider


def normalize_web_search_recency(value: Any) -> str | None:
    if value is None or value == "":
        return None
    recency = str(value).strip().lower()
    if recency not in WEB_SEARCH_RECENCY:
        choices = ", ".join(WEB_SEARCH_RECENCY)
        raise WebSearchProviderError(f"recency must be one of: {choices}")
    return recency


class DDGSWebSearcher:
    """Ranked public-web discovery through the no-key DDGS metasearch client."""

    provider_name = "ddgs"

    def __init__(
        self,
        *,
        timeout_seconds: int = DEFAULT_SEARCH_TIMEOUT_SECONDS,
        region: str = DEFAULT_SEARCH_REGION,
        safesearch: str = DEFAULT_SEARCH_SAFESEARCH,
    ) -> None:
        self._timeout_seconds = timeout_seconds
        self._region = region
        self._safesearch = safesearch

    def search(
        self, query: str, *, num_results: int, recency: str | None = None
    ) -> list[WebSearchResult]:
        with provider_operation(self.provider_name, "search"):
            return self._search(query, num_results=num_results, recency=recency)

    def _search(
        self, query: str, *, num_results: int, recency: str | None
    ) -> list[WebSearchResult]:
        limit = _bounded_result_count(num_results)
        timelimit = _DDGS_TIMELIMIT[recency] if recency else None
        try:
            for attempt in range(1, _DDGS_ATTEMPTS + 1):
                try:
                    raw_results = DDGS(timeout=self._timeout_seconds).text(
                        query,
                        region=self._region,
                        safesearch=self._safesearch,
                        timelimit=timelimit,
                        max_results=limit,
                        backend=_DDGS_WEB_BACKENDS,
                    )
                    break
                except DDGSTimeoutException:
                    raise
                except Exception:
                    if attempt == _DDGS_ATTEMPTS:
                        raise
            return _deduplicate_results(
                WebSearchResult(
                    title=_optional_string(item.get("title")),
                    url=_public_result_url(item.get("href") or item.get("url")),
                    snippet=_optional_string(item.get("body") or item.get("description")),
                    source_engine="ddgs",
                )
                for item in raw_results
                if isinstance(item, dict)
            )[:limit]
        except WebSearchProviderError:
            raise
        except Exception as exc:
            raise WebSearchProviderError(
                "DDGS web search failed; the upstream search engines may be throttling requests"
            ) from exc


class SearXNGWebSearcher:
    """Ranked discovery through one operator-configured SearXNG instance."""

    provider_name = "searxng"

    def __init__(
        self,
        *,
        base_url: str,
        timeout_seconds: int = DEFAULT_SEARCH_TIMEOUT_SECONDS,
        news: bool = False,
    ) -> None:
        self._base_url = _validated_searxng_base_url(base_url)
        self._timeout_seconds = timeout_seconds
        self._category = "news" if news else "general"

    def search(
        self, query: str, *, num_results: int, recency: str | None = None
    ) -> list[WebSearchResult]:
        with provider_operation(self.provider_name, "search"):
            return self._search(query, num_results=num_results, recency=recency)

    def _search(
        self, query: str, *, num_results: int, recency: str | None
    ) -> list[WebSearchResult]:
        limit = _bounded_result_count(num_results)
        params = {"q": query, "categories": self._category, "language": "en-US"}
        if recency:
            params["time_range"] = recency
        try:
            with httpx.Client(
                timeout=self._timeout_seconds,
                follow_redirects=False,
                headers={"User-Agent": "Lodge web search"},
            ) as client:
                response = client.get(f"{self._base_url}/search", params=params)
        except httpx.TimeoutException as exc:
            raise WebSearchProviderError("SearXNG web search timed out") from exc
        except httpx.HTTPError as exc:
            raise WebSearchProviderError("SearXNG web search request failed") from exc

        if 300 <= response.status_code < 400:
            raise WebSearchProviderError("SearXNG returned an unexpected redirect")
        if response.status_code == 429:
            raise WebSearchProviderError("SearXNG rate-limited the search request")
        if response.status_code >= 400:
            raise WebSearchProviderError(
                f"SearXNG rejected the search request with HTTP {response.status_code}"
            )

        results = _parse_searxng_response(response)
        return _deduplicate_results(results)[:limit]


def _parse_searxng_response(response: httpx.Response) -> list[WebSearchResult]:
    try:
        payload = response.json()
    except ValueError:
        return _parse_searxng_html(response.text)
    if not isinstance(payload, dict) or not isinstance(payload.get("results"), list):
        raise WebSearchProviderError("SearXNG returned an invalid result contract")

    results: list[WebSearchResult] = []
    for item in payload["results"]:
        if not isinstance(item, dict):
            continue
        engines = item.get("engines")
        source_engine = None
        if isinstance(engines, list):
            source_engine = (
                ",".join(text for value in engines if (text := _optional_string(value))) or None
            )
        elif isinstance(engines, str):
            source_engine = _optional_string(engines)
        results.append(
            WebSearchResult(
                title=_optional_string(item.get("title")),
                url=_public_result_url(item.get("url")),
                snippet=_optional_string(item.get("content")),
                source_engine=source_engine or "searxng",
                published_at=_optional_string(item.get("publishedDate")),
            )
        )
    return results


def _parse_searxng_html(document: str) -> list[WebSearchResult]:
    """Support stock SearXNG installations whose enabled format is HTML only."""
    soup = BeautifulSoup(document, "html.parser")
    results: list[WebSearchResult] = []
    for article in soup.select("article.result"):
        link = article.select_one("h3 a")
        if link is None:
            continue
        engines = [
            text
            for element in article.select(".engines span, .engines a, .engine")
            if (text := _optional_string(element.get_text(" ", strip=True)))
        ]
        snippet_element = article.select_one(".content, p.content")
        results.append(
            WebSearchResult(
                title=_optional_string(link.get_text(" ", strip=True)),
                url=_public_result_url(link.get("href")),
                snippet=(
                    _optional_string(snippet_element.get_text(" ", strip=True))
                    if snippet_element is not None
                    else None
                ),
                source_engine=",".join(engines) or "searxng",
            )
        )
    if not results and _looks_like_bot_challenge(document):
        raise WebSearchProviderError("SearXNG returned a bot challenge instead of results")
    return results


def _validated_searxng_base_url(value: str) -> str:
    raw = str(value or "").strip()
    if not raw:
        raise WebSearchConfigurationError(
            "SearXNG is not configured; set searxng_base_url in Admin > Config"
        )
    parsed = urlsplit(raw)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise WebSearchConfigurationError("searxng_base_url must be an http(s) URL with a host")
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise WebSearchConfigurationError(
            "searxng_base_url cannot contain credentials, a query, or a fragment"
        )
    hostname = parsed.hostname.rstrip(".").lower()
    if hostname in _BLOCKED_SERVICE_HOSTNAMES:
        raise WebSearchConfigurationError("searxng_base_url cannot target a metadata host")
    try:
        address = ipaddress.ip_address(hostname)
    except ValueError:
        address = None
    if address is not None and (
        str(address) in _BLOCKED_SERVICE_IPS or address.is_link_local or address.is_multicast
    ):
        raise WebSearchConfigurationError(
            "searxng_base_url cannot target a link-local or multicast address"
        )
    return raw.rstrip("/")


def _public_result_url(value: Any) -> str | None:
    url = _optional_string(value)
    if url is None:
        return None
    parsed = urlsplit(url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return None
    return url


def _deduplicate_results(results: Iterable[WebSearchResult]) -> list[WebSearchResult]:
    seen: set[str] = set()
    unique: list[WebSearchResult] = []
    for result in results:
        if result.url is None or result.url in seen:
            continue
        seen.add(result.url)
        unique.append(result)
    return unique


def _bounded_result_count(value: int) -> int:
    try:
        count = int(value)
    except (TypeError, ValueError) as exc:
        raise WebSearchProviderError("num_results must be an integer") from exc
    return max(1, min(count, MAX_WEB_SEARCH_RESULTS))


def _looks_like_bot_challenge(document: str) -> bool:
    lowered = document.lower()
    return "not a bot" in lowered or "captcha" in lowered or "proof-of-work" in lowered


def _optional_string(value: Any) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


__all__ = [
    "DDGSWebSearcher",
    "DEFAULT_WEB_SEARCH_PROVIDER",
    "MAX_WEB_SEARCH_RESULTS",
    "RESEARCH_USER_AGENT",
    "SearXNGWebSearcher",
    "WEB_SEARCH_PROVIDERS",
    "WEB_SEARCH_RECENCY",
    "WEB_SEARCH_RECENCY_WINDOW",
    "WebSearchConfigurationError",
    "WebSearchProviderError",
    "WebSearchResult",
    "normalize_web_search_provider",
    "normalize_web_search_recency",
]
