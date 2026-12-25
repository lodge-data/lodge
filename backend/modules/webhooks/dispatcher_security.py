"""Signing and send-time URL safety helpers for webhooks."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
from typing import Any


def _is_unsafe_ip(addr_str: str) -> bool:
    import ipaddress

    from lodge_egress import is_blocked_address

    try:
        addr = ipaddress.ip_address(addr_str)
    except ValueError:
        return False
    return bool(is_blocked_address(addr))


def _send_url_is_safe(url: str) -> bool:
    """Re-resolve the URL's host at send time and refuse if it
    points to a private/loopback/link-local address. Closes the
    DNS-rebinding TOCTOU that register-time validation deferred to this layer:
    register-time validation can't protect against a hostname
    whose DNS records get swapped to an internal IP between
    register + send.

    Returns True (safe) for:
    - any public IP literal
    - any DNS name that resolves to all-public addresses
    - unresolvable hosts (the downstream POST will fail anyway;
      we don't want the guard to become an alternate rejection
      path that masks "network's down" vs "bad host")

    Returns False on any private/loopback/link-local resolution.
    """
    import socket
    from urllib.parse import urlparse

    parsed = urlparse(url)
    if not parsed.hostname:
        return False
    # Already-IP-literal shortcut.
    hostname = str(parsed.hostname)
    if _is_unsafe_ip(hostname):
        return False
    try:
        infos = socket.getaddrinfo(hostname, None)
    except socket.gaierror:
        # Let the downstream POST fail — caller logs the transport
        # error. Not our job to distinguish "no DNS" from
        # "private IP on purpose".
        return True
    for info in infos:
        if _is_unsafe_ip(str(info[4][0])):
            return False
    return True


# ---------------------------------------------------------------------------
# Signing
# ---------------------------------------------------------------------------


def _canonical_body(payload: dict[str, Any]) -> bytes:
    """Produce the canonical byte sequence we sign. Sorted keys +
    compact separators so the signature is reproducible on the
    receiver side regardless of JSON serializer quirks."""
    return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _sign(body: bytes, secret: str) -> str:
    sig = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).digest()
    return base64.b64encode(sig).decode("ascii")

__all__ = ["_canonical_body", "_is_unsafe_ip", "_send_url_is_safe", "_sign"]
