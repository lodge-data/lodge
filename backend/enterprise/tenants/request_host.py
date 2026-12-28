"""The browser-facing host of a request, and the tenant domain it names.

Every place that derives something from the host a browser used (tenant
gating, branding, SSO redirect URIs, passkey origins, IDE framing) goes through
this module, so they cannot disagree about which host that was or whether it
may be trusted.

* ``X-Forwarded-Host`` / ``X-Forwarded-Proto`` count only when the deployment
  sets ``LODGE_TRUST_PROXY_HEADERS``. Any direct client can fabricate them.
* A host names a tenant only through a **verified** ``tenant_custom_domains``
  row. Pending, failed and removed domains resolve to nothing, so the host is
  treated as an ordinary Lodge host.
* The lookup runs with no ambient tenant. ``tenant_custom_domains`` is policed
  by tenant row security, so an authenticated request for tenant A would
  otherwise never see tenant B's domain and a host check would pass by
  accident.
* Every authenticated request asks, so answers (including "not a tenant
  domain") are kept per process for ``HOST_CACHE_SECONDS``. Domain changes
  made in this process clear it at once (``forget_cached_hosts``); other
  processes follow within the TTL. Async callers use
  ``resolve_request_host_tenant_async``, which reaches the database off the
  event loop on a miss.
"""

from __future__ import annotations

import asyncio
import threading
import time
import uuid
from collections import OrderedDict
from dataclasses import dataclass
from typing import Optional
from urllib.parse import urlsplit

from fastapi import Request

from backend.config import settings
from backend.core.middleware.tenant_context import tenant_scope

_STATE_ATTR = "lodge_host_tenant"
_UNRESOLVED = object()
HOST_CACHE_SECONDS = 30.0
#: Bounds the cache against requests that invent Host headers.
#: Bounds each cache. Answers for unknown hosts are kept apart, so a flood of
#: invented Host headers can only evict other unknown hosts, never a domain.
_HOST_CACHE_ENTRIES = 2048


@dataclass(frozen=True)
class _Binding:
    tenant_id: uuid.UUID
    domain_id: uuid.UUID
    domain: str


_known_domains: OrderedDict[str, tuple[float, _Binding]] = OrderedDict()
_unknown_hosts: OrderedDict[str, float] = OrderedDict()
_host_cache_lock = threading.Lock()


def forget_cached_hosts() -> None:
    """Drop every cached answer; called whenever a domain is added, verified or removed."""
    with _host_cache_lock:
        _known_domains.clear()
        _unknown_hosts.clear()


def _cached_binding(domain: str) -> object:
    now = time.monotonic()
    with _host_cache_lock:
        known = _known_domains.get(domain)
        if known is not None and known[0] > now:
            return known[1]
        unknown = _unknown_hosts.get(domain)
        if unknown is not None and unknown > now:
            return None
        return _UNRESOLVED


def _remember(domain: str, binding: Optional[_Binding]) -> None:
    expires = time.monotonic() + HOST_CACHE_SECONDS
    with _host_cache_lock:
        if binding is None:
            _unknown_hosts[domain] = expires
            _unknown_hosts.move_to_end(domain)
            while len(_unknown_hosts) > _HOST_CACHE_ENTRIES:
                _unknown_hosts.popitem(last=False)
            return
        _known_domains[domain] = (expires, binding)
        _known_domains.move_to_end(domain)
        while len(_known_domains) > _HOST_CACHE_ENTRIES:
            _known_domains.popitem(last=False)


def _domain_of(host: str) -> Optional[str]:
    """The canonical domain a Host value names; ``None`` for anything that is not one."""
    from backend.enterprise.tenants.domains import host_to_domain

    return host_to_domain(host)


@dataclass(frozen=True)
class HostTenant:
    """A verified custom domain the request arrived on."""

    tenant_id: uuid.UUID
    domain_id: uuid.UUID
    domain: str
    origin: str


def _single_value(value: Optional[str]) -> Optional[str]:
    """One forwarded value. A comma-joined chain is refused, never guessed at."""
    if value is None:
        return None
    candidate = value.strip()
    if not candidate or "," in candidate:
        return None
    return candidate


def request_host(request: Request) -> Optional[str]:
    """The raw host (with any port) the browser used, honouring proxies only when trusted."""
    if settings.trust_proxy_headers:
        forwarded = request.headers.get("x-forwarded-host")
        if forwarded is not None:
            return _single_value(forwarded)
    return _single_value(request.headers.get("host"))


def request_scheme(request: Request) -> str:
    """``https`` or ``http``, honouring ``X-Forwarded-Proto`` only when trusted."""
    if settings.trust_proxy_headers:
        forwarded = _single_value(request.headers.get("x-forwarded-proto"))
        if forwarded in {"http", "https"}:
            return forwarded
    return "https" if request.url.scheme == "https" else "http"


def _origin_for(request: Request, host: str) -> Optional[str]:
    parsed = urlsplit(f"//{host}")
    try:
        port = parsed.port
    except ValueError:
        return None
    if not parsed.hostname or parsed.username is not None or parsed.path:
        return None
    netloc = parsed.hostname if port is None else f"{parsed.hostname}:{port}"
    return f"{request_scheme(request)}://{netloc}"


def _host_tenant(request: Request, host: str, binding: Optional[_Binding]) -> Optional[HostTenant]:
    if binding is None:
        return None
    origin = _origin_for(request, host)
    if origin is None:
        return None
    return HostTenant(
        tenant_id=binding.tenant_id,
        domain_id=binding.domain_id,
        domain=binding.domain,
        origin=origin,
    )


def _known(request: Request) -> object:
    """The answer for this request without touching the database, or ``_UNRESOLVED``."""
    known = getattr(request.state, _STATE_ATTR, _UNRESOLVED)
    if known is not _UNRESOLVED:
        return known
    host = request_host(request)
    if host is None:
        setattr(request.state, _STATE_ATTR, None)
        return None
    domain = _domain_of(host)
    if domain is None:
        # An IP literal, a bare name or garbage: never a tenant domain, and
        # never worth a database read or a cache entry.
        setattr(request.state, _STATE_ATTR, None)
        return None
    binding = _cached_binding(domain)
    if binding is _UNRESOLVED:
        return _UNRESOLVED
    resolved = _host_tenant(request, host, binding)  # type: ignore[arg-type]
    setattr(request.state, _STATE_ATTR, resolved)
    return resolved


def resolve_request_host_tenant(request: Request) -> Optional[HostTenant]:
    """The verified tenant domain this request arrived on, or ``None``."""
    known = _known(request)
    if known is not _UNRESOLVED:
        return known  # type: ignore[return-value]
    host = request_host(request) or ""
    domain = _domain_of(host)
    binding = _lookup(domain) if domain is not None else None
    if domain is not None:
        _remember(domain, binding)
    resolved = _host_tenant(request, host, binding)
    setattr(request.state, _STATE_ATTR, resolved)
    return resolved


async def resolve_request_host_tenant_async(request: Request) -> Optional[HostTenant]:
    """As :func:`resolve_request_host_tenant`, with a cache miss read off the event loop."""
    known = _known(request)
    if known is not _UNRESOLVED:
        return known  # type: ignore[return-value]
    return await asyncio.to_thread(resolve_request_host_tenant, request)


def _lookup(domain: str) -> Optional[_Binding]:
    from backend.core.db.session import get_session
    from backend.enterprise.tenants.domains import resolve_domain_by_host
    from backend.modules.public_apps.subdomains import resolve_subdomain_publication

    with tenant_scope(None), get_session() as session:
        row = resolve_domain_by_host(session, host=domain)
        if row is not None:
            return _Binding(tenant_id=row.tenant_id, domain_id=row.id, domain=row.domain)
        pub = resolve_subdomain_publication(session, domain=domain)
        if pub is not None and pub.tenant_id is not None:
            return _Binding(tenant_id=pub.tenant_id, domain_id=pub.id, domain=domain)
        return None


def configured_frontend_origin() -> Optional[str]:
    """``LODGE_FRONTEND_URL`` without a trailing slash, or ``None`` when unset."""
    return (settings.frontend_url or "").strip().rstrip("/") or None


def request_public_origin(request: Request) -> Optional[str]:
    """The origin a browser-facing URL for this request should use.

    The verified custom domain the request arrived on, else the deployment's
    configured ``LODGE_FRONTEND_URL`` (``None`` when that is unset). A Host
    header that names no verified domain is never echoed back.
    """
    host_tenant = resolve_request_host_tenant(request)
    if host_tenant is not None:
        return host_tenant.origin
    return configured_frontend_origin()


async def request_public_origin_async(request: Request) -> Optional[str]:
    """As :func:`request_public_origin`, with a cache miss read off the event loop."""
    host_tenant = await resolve_request_host_tenant_async(request)
    if host_tenant is not None:
        return host_tenant.origin
    return configured_frontend_origin()


__all__ = [
    "HOST_CACHE_SECONDS",
    "HostTenant",
    "configured_frontend_origin",
    "forget_cached_hosts",
    "request_host",
    "request_public_origin",
    "request_public_origin_async",
    "resolve_request_host_tenant",
    "resolve_request_host_tenant_async",
]
