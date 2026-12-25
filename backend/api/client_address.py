"""The caller's network address as Lodge's edge saw it, for per-address limits."""

from __future__ import annotations

from fastapi import Request

from backend.config import settings


def client_address(request: Request) -> str:
    """nginx's view of the caller: ``X-Real-IP`` is set from ``$remote_addr``.

    ``X-Forwarded-For`` keeps whatever the client sent, so the address uvicorn
    derives from it can be chosen by the caller. Only honor ``X-Real-IP`` when
    Lodge runs behind a trusted reverse proxy (``LODGE_TRUST_PROXY_HEADERS``).
    """

    if settings.trust_proxy_headers:
        real_ip = request.headers.get("x-real-ip")
        if real_ip:
            return real_ip.strip()
    return request.client.host if request.client else "unknown"


__all__ = ["client_address"]
