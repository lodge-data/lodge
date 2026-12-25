"""Safety and fallback-reason helpers for the LLM ontology proposer."""

from __future__ import annotations

import ipaddress
import re
from typing import Optional
from urllib.parse import urlparse

_REASON_MAX_CHARS = 240


def _truncate_reason(reason: str) -> str:
    """Cap reason length so the proposal_payload doesn't bloat."""
    if len(reason) <= _REASON_MAX_CHARS:
        return reason
    return reason[: _REASON_MAX_CHARS - 1] + "…"


_SECRET_PATTERNS = [
    re.compile(r"\bsk-[A-Za-z0-9_\-]{16,}\b"),
    re.compile(r"\bBearer\s+\S+", re.IGNORECASE),
    re.compile(r"\bapi[-_]?key\s*[=:]\s*\S+", re.IGNORECASE),
    re.compile(r"\bauthorization\s*[:=]\s*\S+", re.IGNORECASE),
]


def _scrub_secrets(text: str) -> str:
    """Mask token-shaped substrings before persisting / returning."""
    out = text
    for pat in _SECRET_PATTERNS:
        out = pat.sub("<redacted>", out)
    return out


def _validate_base_url(url: Optional[str]) -> None:
    """SSRF guard for the operator-supplied LLM base URL."""
    if url is None or url == "":
        return
    if not isinstance(url, str) or len(url) > 2048:
        raise ValueError("base_url length invalid")
    for control in ("\r", "\n", "\x00"):
        if control in url:
            raise ValueError("base_url must not contain control characters")
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise ValueError(f"base_url scheme must be http or https, got {parsed.scheme!r}")
    host = parsed.hostname
    if not host:
        raise ValueError("base_url must include a host")
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        if host.lower() in {"localhost", "ip6-localhost"}:
            raise ValueError(f"base_url host {host!r} is not allowed")
        return
    if addr.is_loopback or addr.is_private or addr.is_link_local or addr.is_multicast:
        raise ValueError(f"base_url IP {host!r} is in a blocked range")
