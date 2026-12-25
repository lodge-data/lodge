"""Fetch-target network safety checks for web corpus crawls."""

from __future__ import annotations

import ipaddress
import socket
from collections.abc import Callable
from urllib.parse import urlsplit

from backend.modules.web_corpus.url import CanonicalUrl

_BLOCKED_HOSTNAMES = frozenset({"metadata", "metadata.gce", "metadata.google.internal"})


def public_fetch_target_allowed(
    canonical: CanonicalUrl,
    *,
    resolver: Callable[[str], list[str]] | None = None,
) -> tuple[bool, str]:
    """Return whether a crawl target resolves only to public network addresses."""

    host = (urlsplit(canonical.url).hostname or "").lower().strip(".")
    if not host:
        return False, "missing_host"
    if host in _BLOCKED_HOSTNAMES:
        return False, "metadata_service_hostname"

    literal = _ip_address(host)
    if literal is not None:
        return _public_ip_allowed(literal)

    try:
        addresses = _resolve_host(host, resolver=resolver)
    except OSError as exc:
        return False, f"dns_lookup_failed:{exc.__class__.__name__}"
    if not addresses:
        return False, "dns_lookup_empty"
    for raw_address in addresses:
        address = _ip_address(raw_address)
        if address is None:
            continue
        allowed, reason = _public_ip_allowed(address)
        if not allowed:
            return False, reason
    return True, "ok"


def _resolve_host(
    host: str,
    *,
    resolver: Callable[[str], list[str]] | None,
) -> list[str]:
    if resolver is not None:
        return resolver(host)
    addresses: list[str] = []
    for _, _, _, _, sockaddr in socket.getaddrinfo(host, None):
        address = sockaddr[0]
        if isinstance(address, str):
            addresses.append(address)
    return addresses


def _public_ip_allowed(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> tuple[bool, str]:
    if address.is_private:
        return False, "private_address"
    if address.is_loopback:
        return False, "loopback_address"
    if address.is_link_local:
        return False, "link_local_address"
    if address.is_multicast:
        return False, "multicast_address"
    if address.is_reserved:
        return False, "reserved_address"
    if address.is_unspecified:
        return False, "unspecified_address"
    return True, "ok"


def _ip_address(value: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    try:
        return ipaddress.ip_address(value)
    except ValueError:
        return None


__all__ = ["public_fetch_target_allowed"]
