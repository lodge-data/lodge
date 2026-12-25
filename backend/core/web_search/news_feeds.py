"""Free, dated news discovery through the Google News and Bing News RSS feeds.

DDGS news search depends on DuckDuckGo, which refuses datacenter traffic, so
it returns nothing from a cloud host. Both feeds here answer from anywhere and
carry a publication date and a publisher on every item, which is what news
research needs. Requests go only to the two fixed feed hosts.

Google News item links are Google redirect pages. The publisher's own site is
returned separately; search the headline to reach the article itself.
"""

from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from html import unescape
from urllib.parse import parse_qs, urlsplit
from xml.etree.ElementTree import Element

import httpx
from defusedxml import ElementTree as ET
from defusedxml.common import DefusedXmlException

from backend.core.utils.datetime import parse_iso_instant, to_aware_utc
from backend.core.web_search.providers import (
    DEFAULT_SEARCH_TIMEOUT_SECONDS,
    RESEARCH_USER_AGENT,
    WEB_SEARCH_RECENCY_WINDOW,
    WebSearchProviderError,
    WebSearchResult,
    _bounded_result_count,
    _optional_string,
    _public_result_url,
)
from backend.modules.metering.operation import provider_operation

_GOOGLE_NEWS_URL = "https://news.google.com/rss/search"
_BING_NEWS_URL = "https://www.bing.com/news/search"
_GOOGLE_WHEN = {"day": "1d", "week": "7d", "month": "30d", "year": "1y"}
_HEADERS = {"User-Agent": RESEARCH_USER_AGENT, "Accept-Language": "en-US,en;q=0.9"}
_TAG = re.compile(r"<[^>]+>")


class NewsFeedSearcher:
    """Dated news results merged from Google News and Bing News."""

    provider_name = "news_feeds"

    def __init__(self, *, timeout_seconds: int = DEFAULT_SEARCH_TIMEOUT_SECONDS) -> None:
        self._timeout_seconds = timeout_seconds

    def search(
        self, query: str, *, num_results: int, recency: str | None = None
    ) -> list[WebSearchResult]:
        with provider_operation(self.provider_name, "search"):
            return self._search(query, num_results=num_results, recency=recency)

    def _search(
        self, query: str, *, num_results: int, recency: str | None
    ) -> list[WebSearchResult]:
        limit = _bounded_result_count(num_results)
        google_query = f"{query} when:{_GOOGLE_WHEN[recency]}" if recency else query
        feeds = (
            (
                "google_news",
                _GOOGLE_NEWS_URL,
                {"q": google_query, "hl": "en-US", "gl": "US", "ceid": "US:en"},
            ),
            ("bing_news", _BING_NEWS_URL, {"q": query, "format": "rss"}),
        )
        results: list[WebSearchResult] = []
        failures: list[str] = []
        with (
            httpx.Client(
                timeout=self._timeout_seconds, follow_redirects=False, headers=_HEADERS
            ) as client,
            ThreadPoolExecutor(max_workers=len(feeds)) as pool,
        ):
            pending = [pool.submit(_fetch_feed, client, *feed) for feed in feeds]
            for future in pending:
                try:
                    results.extend(future.result())
                except WebSearchProviderError as exc:
                    failures.append(str(exc))
        if failures and not results:
            raise WebSearchProviderError("; ".join(failures))
        if recency:
            cutoff = datetime.now(timezone.utc) - WEB_SEARCH_RECENCY_WINDOW[recency]
            results = [item for item in results if _is_after(item.published_at, cutoff)]
        return _newest_first_unique(results)[:limit]


def _fetch_feed(
    client: httpx.Client, engine: str, url: str, params: dict[str, str]
) -> list[WebSearchResult]:
    try:
        response = client.get(url, params=params)
    except httpx.TimeoutException as exc:
        raise WebSearchProviderError(f"{engine} timed out") from exc
    except httpx.HTTPError as exc:
        raise WebSearchProviderError(f"{engine} request failed") from exc
    if response.status_code != 200:
        raise WebSearchProviderError(f"{engine} returned HTTP {response.status_code}")
    try:
        channel = ET.fromstring(response.content).find("channel")
    except (ET.ParseError, DefusedXmlException) as exc:
        raise WebSearchProviderError(f"{engine} returned an unreadable feed") from exc
    if channel is None:
        raise WebSearchProviderError(f"{engine} returned a feed without a channel")
    parse = _google_item if engine == "google_news" else _bing_item
    return [result for item in channel.findall("item") if (result := parse(item)) is not None]


def _google_item(item: Element) -> WebSearchResult | None:
    title = _optional_string(item.findtext("title"))
    url = _public_result_url(item.findtext("link"))
    if title is None or url is None:
        return None
    source = item.find("source")
    publisher = _optional_string(source.text) if source is not None else None
    # Google appends " - <publisher>" to every headline.
    if publisher and title.endswith(f" - {publisher}"):
        title = title[: -len(publisher) - 3].rstrip()
    publisher_url = _public_result_url(source.get("url")) if source is not None else None
    return WebSearchResult(
        title=title,
        url=url,
        snippet=f"Publisher site: {publisher_url}" if publisher_url else None,
        source_engine="google_news",
        published_at=_iso_date(item.findtext("pubDate")),
        publisher=publisher,
    )


def _bing_item(item: Element) -> WebSearchResult | None:
    title = _optional_string(item.findtext("title"))
    link = _optional_string(item.findtext("link"))
    if title is None or link is None:
        return None
    # Bing wraps the article in a click-tracking link whose url parameter is
    # the article itself.
    url = _public_result_url((parse_qs(urlsplit(link).query).get("url") or [link])[0])
    if url is None:
        return None
    description = _optional_string(
        " ".join(_TAG.sub(" ", unescape(item.findtext("description") or "")).split())
    )
    return WebSearchResult(
        title=title,
        url=url,
        snippet=description,
        source_engine="bing_news",
        published_at=_iso_date(item.findtext("pubDate")),
        publisher=_optional_string(urlsplit(url).hostname),
    )


def _iso_date(value: str | None) -> str | None:
    if not value:
        return None
    try:
        parsed = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    return to_aware_utc(parsed).astimezone(timezone.utc).isoformat()


def _is_after(published_at: str | None, cutoff: datetime) -> bool:
    if published_at is None:
        return False
    return parse_iso_instant(published_at) >= cutoff


def _newest_first_unique(results: list[WebSearchResult]) -> list[WebSearchResult]:
    """One result per headline and URL, newest first, undated last."""
    ordered = sorted(results, key=lambda item: item.published_at or "", reverse=True)
    seen: set[str] = set()
    unique: list[WebSearchResult] = []
    for result in ordered:
        keys = {str(result.url), re.sub(r"\W+", " ", str(result.title)).strip().lower()}
        if keys & seen:
            continue
        seen.update(keys)
        unique.append(result)
    return unique


__all__ = ["NewsFeedSearcher"]
