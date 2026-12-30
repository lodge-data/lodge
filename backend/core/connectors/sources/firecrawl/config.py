"""Configuration constants and validation helpers for the Firecrawl connector."""

from __future__ import annotations

import os
import string
import uuid
from typing import Any
from urllib.parse import urlsplit

import httpx

from backend.core.connectors.sources.config_coerce import (
    coerce_int,
    coerce_string_list,
    coerce_uuid,
)
from backend.core.connectors.sources.errors import (
    MAX_ERROR_MESSAGE_LEN,
    redact_secrets,
)

_SAAS_BASE_URL = "https://api.firecrawl.dev"
_DEFAULT_BASE_URL = os.getenv(
    "LODGE_FIRECRAWL_DEFAULT_BASE_URL", "http://host.docker.internal:3002"
)
FIRECRAWL_SAAS_BASE_URL = _SAAS_BASE_URL
FIRECRAWL_DEFAULT_BASE_URL = _DEFAULT_BASE_URL


def firecrawl_key(own_key: Any, base_url: str) -> str:
    """The person's own key, or the deployment's for the deployment's own crawler.

    The deployment's key is never sent to an address someone typed in.
    """
    key = own_key.strip() if isinstance(own_key, str) else ""
    if key or base_url.rstrip("/") != _DEFAULT_BASE_URL.rstrip("/"):
        return key
    return (os.getenv("LODGE_FIRECRAWL_API_KEY") or "").strip()


_USER_AGENT = "Mozilla/5.0 (compatible; LodgeFirecrawlBot/1.0; +https://joinlodge.com)"
# Every request to the crawler is retried, so a full-length connect wait per
# attempt stalls callers for minutes when a firewall drops the crawler's
# traffic. Pages may take a long time to render; connecting never should.
_CONNECT_TIMEOUT_SECONDS = 5.0


def firecrawl_http_timeout(seconds: float) -> httpx.Timeout:
    """The timeout every Firecrawl client uses: ``seconds`` to render, 5 to connect."""
    return httpx.Timeout(float(seconds), connect=_CONNECT_TIMEOUT_SECONDS)


_HEALTH_ENDPOINT = "/"
_SCRAPE_ENDPOINT = "/v1/scrape"
_SEARCH_ENDPOINT = "/v1/search"
_MAP_ENDPOINT = "/v1/map"
_CRAWL_ENDPOINT = "/v1/crawl"

OPERATION_SCRAPE = "scrape"
OPERATION_EXTRACT = "extract"
OPERATION_SEARCH = "search"
OPERATION_MAP = "map"
OPERATION_CRAWL = "crawl"
_SUPPORTED_OPERATIONS = (
    OPERATION_SCRAPE,
    OPERATION_EXTRACT,
    OPERATION_SEARCH,
    OPERATION_MAP,
    OPERATION_CRAWL,
)

_SUPPORTED_FORMATS = ("markdown", "html", "rawHtml", "links", "screenshot")
_DEFAULT_FORMATS: tuple[str, ...] = ("markdown",)

_DEFAULT_TIMEOUT_SECONDS = 60
_MIN_TIMEOUT_SECONDS = 5
_MAX_TIMEOUT_SECONDS = 300
_MAX_ITEMS_PER_SYNC = 5000

# Scrape fan-out bounds. A single connector can consume a DataTable containing
# thousands of URLs, while this bound keeps pressure on Firecrawl and Lodge's
# worker predictable. Other operations retain their existing serial behavior.
_DEFAULT_SCRAPE_CONCURRENCY = 8
_MIN_SCRAPE_CONCURRENCY = 1
_MAX_SCRAPE_CONCURRENCY = 32

# Search defaults / bounds
_DEFAULT_SEARCH_LIMIT = 10
_MIN_SEARCH_LIMIT = 1
_MAX_SEARCH_LIMIT = 50
_DEFAULT_SEARCH_LANG = "en"
_DEFAULT_SEARCH_COUNTRY = "us"

# Map defaults / bounds
_DEFAULT_MAP_LIMIT = 5000
_MIN_MAP_LIMIT = 1
_MAX_MAP_LIMIT = 50_000

# Crawl defaults / bounds
_DEFAULT_CRAWL_LIMIT = 100
_MIN_CRAWL_LIMIT = 1
_MAX_CRAWL_LIMIT = 5000
_DEFAULT_CRAWL_MAX_DEPTH = 2
_MIN_CRAWL_MAX_DEPTH = 1
_MAX_CRAWL_MAX_DEPTH = 10
_DEFAULT_CRAWL_MAX_WAIT_SECONDS = 600
_MIN_CRAWL_MAX_WAIT_SECONDS = 30
_MAX_CRAWL_MAX_WAIT_SECONDS = 3600
_DEFAULT_CRAWL_POLL_INTERVAL_SECONDS = 5
_MIN_CRAWL_POLL_INTERVAL_SECONDS = 1
_MAX_CRAWL_POLL_INTERVAL_SECONDS = 60

_DEFAULT_OUTPUT_TABLE_NAMES = {
    OPERATION_SCRAPE: "firecrawl_scrapes",
    OPERATION_EXTRACT: "firecrawl_extractions",
    OPERATION_SEARCH: "firecrawl_search_results",
    OPERATION_MAP: "firecrawl_site_maps",
    OPERATION_CRAWL: "firecrawl_crawl_results",
}

_PRIMARY_KEYS: dict[str, list[str]] = {
    OPERATION_SCRAPE: ["url"],
    OPERATION_EXTRACT: ["lodge_source_url", "lodge_record_index"],
    OPERATION_SEARCH: ["query", "url"],
    OPERATION_MAP: ["source_url", "found_url"],
    OPERATION_CRAWL: ["crawl_source_url", "url"],
}


def native_structured_extraction_available(
    config: dict[str, Any],
    *,
    has_credentials: bool,
) -> bool:
    """Whether a managed Firecrawl connector can request provider-backed JSON.

    Firecrawl Cloud supplies the extraction provider behind its authenticated
    API. A self-hosted deployment only supports JSON extraction when its
    operator explicitly confirms that an AI provider is configured. Ordinary
    scrape/search/map/crawl operations do not need this capability.
    """

    base_url = _normalize_base_url(config.get("api_base_url"))
    if base_url == _SAAS_BASE_URL:
        return has_credentials
    return config.get("self_hosted_native_extraction_enabled") is True


def _url_path_depth(url: str) -> int:
    try:
        path = urlsplit(url).path
    except ValueError:
        return 0
    return sum(1 for segment in path.split("/") if segment)


def _effective_crawl_max_depth(configured_depth: int, source_url: str) -> int:
    """Firecrawl validates maxDepth against the seed URL's path depth.

    Lodge's UI presents crawl depth as the operator's crawl setting for the
    source, but deep URLs such as SEC filing HTML paths can already exceed that
    number before Firecrawl even starts. Lift the submitted depth only enough to
    satisfy Firecrawl's URL-depth validation while keeping the connector bound.
    """

    return min(_MAX_CRAWL_MAX_DEPTH, max(configured_depth, _url_path_depth(source_url)))


class FirecrawlConfigError(ValueError):
    """Operator-supplied config is missing required fields or has a bad shape."""


def _is_firecrawl_error_row(row: dict[str, Any]) -> bool:
    return row.get("status") == "error" or row.get("lodge_extraction_status") == "error"


def _summarize_error_rows(rows: list[dict[str, Any]]) -> str:
    messages: list[str] = []
    seen: set[str] = set()
    for row in rows:
        raw = row.get("error") or row.get("lodge_extraction_error")
        if not isinstance(raw, str) or not raw.strip():
            continue
        message = raw.strip()
        if message in seen:
            continue
        seen.add(message)
        messages.append(message)
        if len(messages) >= 3:
            break
    return "; ".join(messages) if messages else "all Firecrawl requests failed"


def _coerce_string_list(value: Any, *, field: str, allow_empty: bool = False) -> list[str]:
    return coerce_string_list(
        value, field=field, allow_empty=allow_empty, error_class=FirecrawlConfigError
    )


def _require_http_urls(items: list[str], *, field: str) -> list[str]:
    for entry in items:
        if not (entry.startswith("http://") or entry.startswith("https://")):
            raise FirecrawlConfigError(
                f"config.{field} entry must start with http:// or https://: {entry!r}"
            )
    return items


def _coerce_formats(value: Any) -> tuple[str, ...]:
    if value is None:
        return _DEFAULT_FORMATS
    if not isinstance(value, list) or not value:
        raise FirecrawlConfigError("config.formats must be a non-empty list when provided.")
    out: list[str] = []
    for entry in value:
        if not isinstance(entry, str):
            raise FirecrawlConfigError(f"config.formats contains non-string entry: {entry!r}")
        if entry not in _SUPPORTED_FORMATS:
            raise FirecrawlConfigError(
                f"config.formats entry {entry!r} is not one of {list(_SUPPORTED_FORMATS)}."
            )
        if entry not in out:
            out.append(entry)
    return tuple(out)


def _coerce_uuid(value: Any, *, field: str) -> uuid.UUID:
    return coerce_uuid(value, field=field, error_class=FirecrawlConfigError)


def _coerce_bounded_int(value: Any, *, field: str, default: int, minimum: int, maximum: int) -> int:
    return coerce_int(
        value,
        field=field,
        default=default,
        minimum=minimum,
        maximum=maximum,
        error_class=FirecrawlConfigError,
    )


def _validate_custom_base_url(stripped: str, *, error_cls: type[Exception], field: str) -> None:
    """Reject obvious private/loopback/metadata overrides at config time.

    Connect-time DNS-rebinding and IP validation is enforced by
    ``lodge_egress.GuardedTransport`` / ``AsyncGuardedTransport``.
    """
    import ipaddress
    from urllib.parse import urlparse

    from lodge_egress import is_blocked_address

    parsed = urlparse(stripped)
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host or parsed.scheme not in {"http", "https"}:
        raise error_cls(f"{field} is not allowed: invalid HTTP(S) URL.")
    if host in {"localhost"} or host.endswith((".localhost", ".local", ".internal")):
        raise error_cls(f"{field} is not allowed: private or local host '{host}'.")
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        return
    if is_blocked_address(addr):
        raise error_cls(f"{field} is not allowed: blocked address '{host}'.")


def _normalize_base_url(value: Any) -> str:
    if value is None:
        return _DEFAULT_BASE_URL
    if not isinstance(value, str):
        raise FirecrawlConfigError("config.api_base_url must be a string.")
    stripped = value.strip().rstrip("/")
    if not stripped:
        return _DEFAULT_BASE_URL
    if not (stripped.startswith("http://") or stripped.startswith("https://")):
        raise FirecrawlConfigError("config.api_base_url must start with http:// or https://.")
    # Allow the operator-configured internal Firecrawl deployment URL verbatim;
    # any user-supplied override must not point at loopback/private/metadata targets.
    if stripped != _DEFAULT_BASE_URL.rstrip("/"):
        _validate_custom_base_url(
            stripped, error_cls=FirecrawlConfigError, field="config.api_base_url"
        )
    return stripped


def _coerce_query_template(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise FirecrawlConfigError("config.query_template must be a string.")
    template = value.strip()
    if not template:
        return None
    if "\x00" in template:
        raise FirecrawlConfigError("config.query_template contains a NUL byte.")
    if len(template) > 2048:
        raise FirecrawlConfigError("config.query_template must be 2048 characters or fewer.")
    return template


def _render_query_template(
    query_template: str,
    row: dict[str, Any],
    columns: list[str],
) -> str:
    values = {
        column: "" if row.get(column) is None else str(row.get(column)).strip()
        for column in columns
    }
    formatter = string.Formatter()
    try:
        parsed = list(formatter.parse(query_template))
    except ValueError as exc:
        raise FirecrawlConfigError("config.query_template is malformed.") from exc
    for _literal, field_name, format_spec, conversion in parsed:
        if field_name is None:
            continue
        if not field_name:
            raise FirecrawlConfigError("config.query_template contains an empty placeholder.")
        if format_spec or conversion or "." in field_name or "[" in field_name:
            raise FirecrawlConfigError(
                "config.query_template only supports simple {column} placeholders."
            )
        if field_name not in values:
            raise FirecrawlConfigError(
                f"config.query_template references unknown column {field_name!r}. "
                f"Available columns: {columns}."
            )
    try:
        rendered = query_template.format(**values)
    except (KeyError, ValueError) as exc:
        raise FirecrawlConfigError("config.query_template is malformed.") from exc
    return " ".join(rendered.split())


def _safe_error(text: str) -> str:
    """Redact + truncate a string for persistence into a row's ``error`` column.

    Centralizes the redact_secrets + MAX_ERROR_MESSAGE_LEN combo so per-
    URL error rows stay consistent with the connector-level error
    messages emitted by ``truncate_error_message`` (which takes
    BaseException, not strings).
    """
    return redact_secrets(text)[:MAX_ERROR_MESSAGE_LEN]


def _short_item(value: str, *, limit: int = 120) -> str:
    normalized = " ".join(value.split())
    if len(normalized) <= limit:
        return normalized
    return f"{normalized[: limit - 1]}..."
