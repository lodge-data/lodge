"""Resolve the browser-facing realtime collaboration endpoint."""

from __future__ import annotations

from urllib.parse import urlsplit

from fastapi import Request

from backend.config import settings

_SAME_ORIGIN = "same-origin"
REALTIME_PATH = "/realtime-collab"


class RealtimeOriginError(ValueError):
    """The inbound request cannot produce a safe public WebSocket origin."""


def browser_realtime_url(request: Request) -> str:
    """Return the configured endpoint or a safe endpoint on the request host.

    ``X-Forwarded-*`` is considered only when the deployment explicitly trusts
    its proxy. This matches tenant-domain resolution and prevents a direct
    client from steering a browser-facing URL with spoofed forwarding headers.
    """

    configured = settings.realtime_hocuspocus_ws_url
    if configured != _SAME_ORIGIN:
        return configured

    host = request.headers.get("host")
    scheme = request.url.scheme
    if settings.trust_proxy_headers:
        host = _single_forwarded_value(request.headers.get("x-forwarded-host")) or host
        scheme = _single_forwarded_value(request.headers.get("x-forwarded-proto")) or scheme

    elif _https_page_on(request, host):
        # Behind a TLS proxy Lodge was not told to trust, the request looks like
        # plain HTTP. The page's own origin says otherwise, and a browser on an
        # HTTPS page refuses ws://.
        scheme = "https"

    if scheme not in {"http", "https"}:
        raise RealtimeOriginError("request scheme must be http or https")
    netloc = _validated_netloc(host)
    websocket_scheme = "wss" if scheme == "https" else "ws"
    return f"{websocket_scheme}://{netloc}{REALTIME_PATH}"


def _https_page_on(request: Request, host: str | None) -> bool:
    return host is not None and request.headers.get("origin") == f"https://{host}"


def _single_forwarded_value(value: str | None) -> str | None:
    if value is None:
        return None
    candidate = value.strip()
    if not candidate or "," in candidate:
        raise RealtimeOriginError("forwarded origin header must contain exactly one value")
    return candidate


def _validated_netloc(host: str | None) -> str:
    if host is None:
        raise RealtimeOriginError("request host is missing")
    candidate = host.strip()
    if not candidate or any(ch in candidate for ch in "/?#\\"):
        raise RealtimeOriginError("request host is malformed")
    parsed = urlsplit(f"//{candidate}")
    if (
        not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.path
        or parsed.query
        or parsed.fragment
    ):
        raise RealtimeOriginError("request host is malformed")
    try:
        parsed.port
    except ValueError as exc:
        raise RealtimeOriginError("request host port is malformed") from exc
    return parsed.netloc


__all__ = ["REALTIME_PATH", "RealtimeOriginError", "browser_realtime_url"]
