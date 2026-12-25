"""Public system status surface.

Unauthenticated ``GET /api/status`` returning per-component
health in user-facing language (``operational`` / ``degraded``
/ ``down``) plus an aggregate ``overall`` status. Designed to
be linked from the login page + bookmarked by institutional
users who want to self-serve "is the system up?" without
paging the operator.

Distinct from:
- ``/healthz/live`` — the orchestrator liveness probe (plaintext
  200 OK; no per-component detail).
- ``/api/admin/system/health`` — the operator-facing dashboard
  that ships raw error details + counters (admin-only).

This endpoint intentionally **strips operator-only detail**.
Status is one of three strings; messages are short user-
facing sentences ("search temporarily unavailable"). No
exception traces, no version strings, no counters. An
attacker probing this endpoint learns only what any user
already would.

Rate-limit posture: the response is cached in-process for
``_CACHE_TTL_SECONDS``. Multiple unauthenticated probes in
quick succession share one probe round-trip; the backend
probes don't hammer Redis/DB/OpenSearch even under a burst.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from threading import Condition, Lock
from typing import Literal, Optional

from fastapi import APIRouter
from pydantic import BaseModel

from backend.config import settings

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/status", tags=["status"])


# Per-component response cache: the backend probes hit Redis
# + DB + OpenSearch, which is fine for operator dashboards
# (admin-auth gated) but exposes an unauth'd amplification
# surface here. A 10-second cache means even a burst of 1000
# req/s only fans out one probe cycle to the backing stores.
_CACHE_TTL_SECONDS = 10.0

_StatusLiteral = Literal["operational", "degraded", "down"]


@dataclass
class _CachedResponse:
    response: "SystemStatusResponse"
    expires_at: float


_cache: Optional[_CachedResponse] = None
_cache_lock = Lock()
# Single-flight guard: when the cache is expired, exactly one
# caller runs the probe; the rest wait on this condition and
# read the refreshed cache. Without this, a burst of N
# concurrent callers at expiry-time would each start their
# own probe cycle — stampede against Redis/DB/OpenSearch.
_probe_in_progress: bool = False
_probe_cv = Condition(_cache_lock)


class ComponentStatus(BaseModel):
    """One component's public-facing health."""

    name: str
    status: _StatusLiteral
    message: Optional[str] = None


class SystemStatusResponse(BaseModel):
    """Public status envelope.

    ``overall`` is ``down`` when any required component is
    down, ``degraded`` when any optional component is down or
    any component is degraded, else ``operational``. The
    frontend renders the whole thing as a simple list so the
    exact ``overall`` computation is mostly a summary number.
    """

    overall: _StatusLiteral
    components: list[ComponentStatus]
    checked_at: datetime


def _probe_database() -> ComponentStatus:
    """DB is required — down → overall=down."""
    try:
        from sqlalchemy import text

        from backend.api.deps import get_session

        with get_session() as session:
            session.execute(text("SELECT 1"))
        return ComponentStatus(name="database", status="operational")
    except Exception:
        logger.warning("public status: database probe failed", exc_info=True)
        return ComponentStatus(
            name="database",
            status="down",
            message="Database is unreachable; core functionality unavailable.",
        )


def _probe_redis() -> ComponentStatus:
    """Redis is required for auth sessions + rate limits."""
    try:
        from backend.core.clients.redis import get_redis

        client = get_redis()
        client.ping()
        return ComponentStatus(name="cache", status="operational")
    except Exception:
        logger.warning("public status: redis probe failed", exc_info=True)
        return ComponentStatus(
            name="cache",
            status="down",
            message="Caching layer is unreachable; sessions may be affected.",
        )


def _probe_search() -> Optional[ComponentStatus]:
    """OpenSearch is optional — skip the tile entirely when
    search isn't enabled so users don't see a "unavailable"
    row for a feature their deployment doesn't have."""
    if not settings.opensearch_enabled:
        return None
    try:
        from backend.core.clients.search import ping

        ok = ping()
    except Exception:
        logger.warning("public status: search probe raised", exc_info=True)
        ok = False
    if ok:
        return ComponentStatus(name="search", status="operational")
    return ComponentStatus(
        name="search",
        status="degraded",
        message="Search is temporarily unavailable; other features work.",
    )


def _probe_object_storage() -> Optional[ComponentStatus]:
    """Object storage backs document downloads + archive
    flows. Degraded (not down) when unreachable — metadata
    + read paths still work on DB-hosted rows.

    Policy on construction failure: surface as ``degraded``
    (not a silent omission). An operator who configured
    ``object_storage_backend=s3`` but forgot the ``boto3``
    install raises ``S3BackendUnavailableError`` here —
    hiding the tile would let the user believe their
    deployment has no object storage feature, when actually
    the feature is configured but broken. That's exactly the
    case a public status page should signal.
    """
    default_backend = (settings.object_storage_backend or "local").strip()
    try:
        from backend.modules.object_storage import get_object_storage

        backend = get_object_storage()
        result = backend.health_check()
    except Exception:
        logger.warning(
            "public status: object_storage construction failed (configured=%s)",
            default_backend,
            exc_info=True,
        )
        return ComponentStatus(
            name="object_storage",
            status="degraded",
            message="Object storage is misconfigured; downloads may fail.",
        )
    if result.writable:
        return ComponentStatus(name="object_storage", status="operational")
    return ComponentStatus(
        name="object_storage",
        status="degraded",
        message="Object storage is temporarily unavailable; downloads may fail.",
    )


# Components whose ``down`` status escalates ``overall`` to
# ``down``. Everything else is ``degraded`` at worst.
_REQUIRED_COMPONENTS: frozenset[str] = frozenset({"database", "cache"})


def _collect_status() -> SystemStatusResponse:
    components: list[ComponentStatus] = [
        _probe_database(),
        _probe_redis(),
    ]
    for maybe in (_probe_search(), _probe_object_storage()):
        if maybe is not None:
            components.append(maybe)

    # ``overall`` is the worst per-component status, with an
    # extra rule: any REQUIRED component down promotes a
    # ``degraded`` aggregate to ``down`` (because without
    # DB/cache the app can't serve real work regardless of
    # how healthy search is).
    overall: _StatusLiteral = "operational"
    for c in components:
        if c.status == "down" and c.name in _REQUIRED_COMPONENTS:
            overall = "down"
            break
        if c.status == "down":
            overall = "degraded"
        elif c.status == "degraded" and overall == "operational":
            overall = "degraded"

    return SystemStatusResponse(
        overall=overall,
        components=components,
        checked_at=datetime.now(timezone.utc),
    )


@router.get("", response_model=SystemStatusResponse)
def public_status() -> SystemStatusResponse:
    """Public, unauthenticated system status. Response cached
    for :data:`_CACHE_TTL_SECONDS` so repeated probes don't
    amplify load on the backing stores. Cache misses are
    single-flighted — exactly ONE caller runs the probe
    cycle per expiry; concurrent callers wait on the cv and
    read the refreshed value.
    """
    global _cache, _probe_in_progress

    def _cache_valid() -> bool:
        return _cache is not None and _cache.expires_at > time.monotonic()

    with _cache_lock:
        if _cache_valid():
            return _cache.response  # type: ignore[union-attr]
        if _probe_in_progress:
            # Someone else is already probing. Wait for them
            # to finish + refresh the cache, then return
            # that. Timeout matches a pessimistic probe
            # worst-case so we eventually fall through to a
            # direct probe rather than hanging forever.
            _probe_cv.wait(timeout=15.0)
            if _cache_valid():
                return _cache.response  # type: ignore[union-attr]
            # Timed out or still stale — fall through and
            # probe ourselves. Rare.
        _probe_in_progress = True
    try:
        fresh = _collect_status()
    finally:
        with _cache_lock:
            _cache = _CachedResponse(
                response=fresh,
                expires_at=time.monotonic() + _CACHE_TTL_SECONDS,
            )
            _probe_in_progress = False
            _probe_cv.notify_all()
    return fresh


def _reset_cache_for_test() -> None:
    """Test-only: clear the cache + single-flight guard so a
    stale fixture value doesn't bleed between tests."""
    global _cache, _probe_in_progress
    with _cache_lock:
        _cache = None
        _probe_in_progress = False
        _probe_cv.notify_all()
