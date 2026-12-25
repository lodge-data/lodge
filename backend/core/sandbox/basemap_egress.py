"""Effective outbound-host policy for Lodge-managed basemaps.

Project allowlists govern customer and agent egress. Basemap URLs are instead
selected by the Lodge operator at deployment time, so making every customer
approve those same hosts duplicates an operator decision they cannot make.
The effective policy remains closed: it contains only the project's explicit
hosts plus the fixed hosts parsed from the validated basemap configuration.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from collections import OrderedDict
from collections.abc import Callable
from typing import Any

from backend.config import settings
from backend.config.basemap import validate_basemap_tile_template
from backend.config.basemap_style import validate_basemap_style_url
from backend.core.sandbox.egress_policy import project_egress_allowlist

_ALLOWLIST_CACHE_TTL_SECONDS = 60.0
_ALLOWLIST_EMPTY_CACHE_TTL_SECONDS = 5.0
_ALLOWLIST_CACHE_MAX_PROJECTS = 4096

allowlist_cache: "OrderedDict[uuid.UUID, tuple[float, frozenset[str], frozenset[str]]]" = (
    OrderedDict()
)
_allowlist_lock = asyncio.Lock()


def configured_basemap_hosts() -> frozenset[str]:
    """Return the fixed hosts selected by validated deployment configuration."""

    hosts = {
        validate_basemap_style_url(url)
        for url in settings.basemap_style_urls.values()
        if url.strip()
    }
    hosts.update(
        validate_basemap_tile_template(template)
        for template in settings.basemap_tile_templates.values()
        if template.strip()
    )
    return frozenset(host.lower().rstrip(".") for host in hosts)


async def effective_basemap_allowlist(
    session_factory: Callable[[], Any],
    project_id: uuid.UUID,
) -> frozenset[str]:
    """Combine customer-approved hosts with Lodge-managed map infrastructure."""

    return await _cached_effective_allowlist(session_factory, project_id)


async def _cached_effective_allowlist(
    session_factory: Callable[[], Any],
    project_id: uuid.UUID,
) -> frozenset[str]:
    now = time.monotonic()
    async with _allowlist_lock:
        entry = allowlist_cache.get(project_id)
        if entry is not None and now - entry[0] < _cache_ttl(entry[1]):
            allowlist_cache.move_to_end(project_id)
            return entry[2]
    project_hosts = await asyncio.to_thread(
        project_egress_allowlist,
        session_factory,
        project_id,
    )
    effective_hosts = project_hosts | configured_basemap_hosts()
    async with _allowlist_lock:
        allowlist_cache[project_id] = (now, project_hosts, effective_hosts)
        allowlist_cache.move_to_end(project_id)
        while len(allowlist_cache) > _ALLOWLIST_CACHE_MAX_PROJECTS:
            allowlist_cache.popitem(last=False)
    return effective_hosts


def _cache_ttl(allowlist: frozenset[str]) -> float:
    return _ALLOWLIST_CACHE_TTL_SECONDS if allowlist else _ALLOWLIST_EMPTY_CACHE_TTL_SECONDS


__all__ = ["allowlist_cache", "configured_basemap_hosts", "effective_basemap_allowlist"]
