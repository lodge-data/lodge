"""Production resolver setup for the document entities asset."""

from __future__ import annotations

import ipaddress
from urllib.parse import urlparse


def validate_llm_base_url(url: str | None, *, error_cls: type[Exception]) -> None:
    """Reject operator-supplied LLM URLs that point at local infrastructure."""

    if url is None or url == "":
        return
    if not isinstance(url, str) or len(url) > 2048:
        length = len(url) if isinstance(url, str) else "-"
        raise error_cls(f"agent base_url length {length} invalid")
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise error_cls(f"agent base_url scheme must be http or https, got {parsed.scheme!r}")
    if not parsed.hostname:
        raise error_cls("agent base_url must include a host")
    for bad in ("\r", "\n", "\x00"):
        if bad in url:
            raise error_cls("agent base_url must not contain control characters")
    try:
        addr = ipaddress.ip_address(parsed.hostname)
    except ValueError:
        return
    if addr.is_private or addr.is_loopback or addr.is_link_local:
        from backend.config import settings as _settings

        if _settings.debug and addr.is_loopback:
            return
        raise error_cls(
            f"agent base_url host is a private/loopback/link-local address ({addr}); "
            "configure a public HTTPS endpoint in the admin LLM settings"
        )


__all__ = ["validate_llm_base_url"]
