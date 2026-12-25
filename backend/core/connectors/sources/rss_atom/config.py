"""Configuration constants and URL safety helpers for RSS / Atom feeds."""

from __future__ import annotations

import hashlib
import ipaddress
import socket
from typing import Callable, Optional
from urllib.parse import urlparse, urlunparse

_DEFAULT_USER_AGENT = "Mozilla/5.0 (compatible; LodgeRSSBot/1.0; +https://joinlodge.com)"
_DEFAULT_OUTPUT_TABLE_NAME = "rss_entries"
_DEFAULT_TIMEOUT_SECONDS = 30
_MIN_TIMEOUT_SECONDS = 5
_MAX_TIMEOUT_SECONDS = 120
_DEFAULT_MAX_ENTRIES_PER_FEED = 200
_MIN_MAX_ENTRIES_PER_FEED = 1
_MAX_MAX_ENTRIES_PER_FEED = 2000
_DEFAULT_INITIAL_LOOKBACK_DAYS = 30
_MIN_INITIAL_LOOKBACK_DAYS = 1
_MAX_INITIAL_LOOKBACK_DAYS = 3650
_MAX_FEEDS_PER_SYNC = 500
_MAX_REDIRECTS_PER_FEED = 5
# Cap on the in-memory feed body. Most RSS/Atom feeds are <100KB; 10MB
# covers even the noisiest WordPress full-content feeds while preventing
# a malicious or misconfigured upstream from OOMing the worker.
_MAX_FEED_BODY_BYTES = 10 * 1024 * 1024

# Cloud metadata-service hostnames are rejected before DNS so an
# attacker who controls the resolver cannot pin these names to public
# IPs at validate-time and switch to internal IPs at fetch-time.
_BLOCKED_HOSTNAMES = frozenset(
    {
        "metadata.google.internal",
        "metadata.gce",
        "metadata",
    }
)


class RSSAtomConfigError(ValueError):
    """Operator-supplied config is missing required fields or has a bad shape."""


def _strip_url_credentials(url: str) -> str:
    """Drop ``user:pass@`` userinfo so logs never echo embedded credentials."""

    try:
        parsed = urlparse(url)
    except (TypeError, ValueError):
        return url
    if not parsed.hostname:
        return url
    netloc = parsed.hostname
    if parsed.port:
        netloc = f"{netloc}:{parsed.port}"
    return urlunparse(parsed._replace(netloc=netloc))


def feed_display_name(url: str) -> str:
    """A feed URL safe to store and show: no userinfo, query, or fragment.

    Feed URLs often carry an access token in the query string. A query is
    replaced by a short digest, so two feeds that differ only by query still
    get distinct names without the token appearing anywhere.
    """
    parsed = urlparse(_strip_url_credentials(url))
    if not parsed.hostname:
        return "feed " + hashlib.sha256(url.encode()).hexdigest()[:8]
    shown = urlunparse(parsed._replace(params="", query="", fragment=""))
    if parsed.query or parsed.fragment:
        digest = hashlib.sha256(f"{parsed.query}#{parsed.fragment}".encode()).hexdigest()[:8]
        shown = f"{shown}?[{digest}]"
    return shown


def _is_safe_feed_url(
    url: str,
    *,
    resolver: Callable[[str], list[str]] | None = None,
) -> tuple[bool, Optional[str]]:
    """Reject SSRF-y URLs before the connector issues an outbound request."""

    try:
        parsed = urlparse(url)
    except (TypeError, ValueError) as exc:
        return False, f"unparseable URL: {exc}"
    if parsed.scheme not in ("http", "https"):
        return False, f"scheme must be http or https, got {parsed.scheme!r}"
    host = (parsed.hostname or "").lower()
    if not host:
        return False, "missing host"
    if host in _BLOCKED_HOSTNAMES:
        return False, f"metadata service hostname {host!r} is blocked"

    if resolver is None:

        def _default_resolver(name: str) -> list[str]:
            results = []
            for _, _, _, _, sockaddr in socket.getaddrinfo(name, None):
                addr = sockaddr[0]
                if isinstance(addr, str):
                    results.append(addr)
            return results

        resolver = _default_resolver

    try:
        addresses = resolver(host)
    except OSError as exc:
        return False, f"dns lookup failed for {host}: {exc}"

    from lodge_egress import is_blocked_address

    for ip_str in addresses:
        try:
            ip = ipaddress.ip_address(ip_str)
        except ValueError:
            continue
        if is_blocked_address(ip):
            return False, f"host {host!r} resolves to non-public address {ip_str}"
    return True, None
