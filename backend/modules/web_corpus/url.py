"""URL normalization for the private web corpus crawler."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Iterable
from urllib.parse import parse_qsl, quote, unquote, urlencode, urljoin, urlsplit, urlunsplit

TRACKING_QUERY_PREFIXES = ("utm_",)
TRACKING_QUERY_KEYS = {
    "fbclid",
    "gca-cat",
    "gclid",
    "gnt-cfr",
    "gnt-djm",
    "mc_cid",
    "mc_eid",
}
MAX_URL_CHARS = 4096
MAX_HOST_CHARS = 512


class UrlRejected(ValueError):
    """Raised when a URL should not enter the crawl frontier."""


@dataclass(frozen=True)
class CanonicalUrl:
    url: str
    url_hash: str
    host: str


def canonicalize_url(url: str, *, base_url: str | None = None) -> CanonicalUrl:
    """Normalize an HTTP(S) URL enough for stable crawl deduplication."""

    try:
        raw = urljoin(base_url, url) if base_url else url
        parts = urlsplit(raw.strip())
    except ValueError as exc:
        raise UrlRejected(str(exc)) from exc
    scheme = parts.scheme.lower()
    if scheme not in {"http", "https"}:
        raise UrlRejected(f"unsupported URL scheme: {parts.scheme!r}")
    if not parts.netloc:
        raise UrlRejected("URL is missing a host")
    if parts.username or parts.password:
        raise UrlRejected("URL must not include userinfo")

    hostname = (parts.hostname or "").lower().strip(".")
    if not hostname:
        raise UrlRejected("URL is missing a hostname")
    if any(ord(ch) < 32 for ch in hostname):
        raise UrlRejected("URL hostname contains control characters")
    try:
        hostname = hostname.encode("idna").decode("ascii")
    except UnicodeError as exc:
        raise UrlRejected("URL hostname is not valid IDNA") from exc

    try:
        port = parts.port
    except ValueError as exc:
        raise UrlRejected(str(exc)) from exc
    include_port = port is not None and not (
        (scheme == "http" and port == 80) or (scheme == "https" and port == 443)
    )
    netloc = hostname if not include_port else f"{hostname}:{port}"
    path = _normalize_path(parts.path)
    query = _normalize_query(parts.query)
    normalized = urlunsplit((scheme, netloc, path, query, ""))
    if len(netloc) > MAX_HOST_CHARS:
        raise UrlRejected(f"URL host exceeds {MAX_HOST_CHARS} characters")
    if len(normalized) > MAX_URL_CHARS:
        raise UrlRejected(f"URL exceeds {MAX_URL_CHARS} characters")
    return CanonicalUrl(
        url=normalized,
        url_hash=hash_url(normalized),
        host=netloc,
    )


def hash_url(canonical_url: str) -> str:
    return hashlib.sha256(canonical_url.encode("utf-8")).hexdigest()


def same_host(url: CanonicalUrl, hosts: Iterable[str]) -> bool:
    allowed = {host.lower() for host in hosts}
    return url.host.lower() in allowed


def robots_url_for(canonical: CanonicalUrl) -> str:
    parts = urlsplit(canonical.url)
    return urlunsplit((parts.scheme, parts.netloc, "/robots.txt", "", ""))


def _normalize_path(path: str) -> str:
    if not path:
        return "/"
    # Decode unreserved-ish escapes for stable hashing, then re-quote unsafe
    # characters without collapsing slashes or dot segments that some servers
    # route deliberately.
    decoded = unquote(path)
    quoted = quote(decoded, safe="/:@!$&'()*+,;=-._~")
    return quoted or "/"


def _normalize_query(query: str) -> str:
    if not query:
        return ""
    pairs: list[tuple[str, str]] = []
    for key, value in parse_qsl(query, keep_blank_values=True):
        lowered = key.lower()
        if lowered in TRACKING_QUERY_KEYS or lowered.startswith(TRACKING_QUERY_PREFIXES):
            continue
        pairs.append((key, value))
    if not pairs:
        return ""
    pairs.sort(key=lambda item: (item[0], item[1]))
    return urlencode(pairs, doseq=True)
