"""Admin endpoint for the System Health page.

Aggregates DB connectivity, Redis connectivity, process uptime, and a
handful of business-relevant counters into a single response so the
admin UI can render it as a card grid.

Distinct from the public `/healthz/live` and `/healthz/ready` probes
which are designed for orchestrators (kubelet, Docker healthcheck) —
the admin endpoint is human-facing and includes things kubelet doesn't
care about.
"""

from __future__ import annotations

import threading
import time
from typing import Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import func, select, text

from backend.api.auth import require_system_admin
from backend.api.deps import get_session
from backend.config import settings
from backend.core.auth.base import AuthUser
from backend.models.access.users import User
from backend.models.audit.logs import AuditLog
from backend.models.documents.documents import Document
from backend.models.projects.projects import Project
from backend.models.usage.token_usage import TokenUsage

router = APIRouter(prefix="/admin/system", tags=["admin", "system"])

# Captured once at module import so the uptime metric is monotonic
# from process start regardless of when the endpoint is first called.
_PROCESS_START = time.monotonic()
_STORAGE_USAGE_CACHE_TTL_SECONDS = 60.0
_STORAGE_USAGE_CACHE_LOCK = threading.Lock()
_STORAGE_USAGE_CACHE: tuple[int, float, ObjectStorageUsageResponse] | None = None


def _clear_object_storage_usage_cache() -> None:
    global _STORAGE_USAGE_CACHE
    with _STORAGE_USAGE_CACHE_LOCK:
        _STORAGE_USAGE_CACHE = None


class HealthCheck(BaseModel):
    name: str
    ok: bool
    detail: Optional[str] = None


class SystemHealthResponse(BaseModel):
    app_name: str
    uptime_seconds: float
    debug: bool
    log_format: str
    sentry_enabled: bool
    metrics_enabled: bool
    checks: list[HealthCheck]
    counters: dict[str, int]


def _check_database() -> HealthCheck:
    try:
        with get_session() as session:
            session.execute(text("SELECT 1"))
        return HealthCheck(name="database", ok=True)
    except Exception as exc:
        return HealthCheck(name="database", ok=False, detail=str(exc)[:200])


def _check_redis() -> HealthCheck:
    try:
        from backend.core.clients.redis import get_redis

        client = get_redis()
        client.ping()
        return HealthCheck(name="redis", ok=True)
    except Exception as exc:
        return HealthCheck(name="redis", ok=False, detail=str(exc)[:200])


def _check_opensearch() -> HealthCheck:
    # Only surfaces when enabled; when disabled the check is omitted
    # from the response so the dashboard doesn't show a spurious
    # "unavailable" tile for operators who haven't opted in yet.
    from backend.core.clients.search import ping

    if ping():
        return HealthCheck(name="opensearch", ok=True)
    return HealthCheck(name="opensearch", ok=False, detail="ping failed")


def _check_object_storage() -> HealthCheck:
    """Probe the configured object-storage backend. Labels the tile
    with the backend type (``local`` / ``s3``) so operators know
    which side to debug when it fails; surfaces a short diagnostic
    on failure without leaking credentials or full error traces."""
    try:
        from backend.modules.object_storage import get_object_storage

        backend = get_object_storage()
        result = backend.health_check()
    except Exception as e:
        # Construction can fail (e.g. S3 backend without boto3).
        # Treat that as an ok=False check rather than letting it
        # break the whole system health endpoint. Use the
        # exception class name rather than its str() so a
        # misconfigured cloud SDK can't leak partial credentials
        # from its error message into admin output.
        return HealthCheck(
            name="object_storage",
            ok=False,
            detail=type(e).__name__,
        )
    name = f"object_storage_{result.backend_type}"
    return HealthCheck(name=name, ok=result.writable, detail=result.error)


class ObjectStorageUsageResponse(BaseModel):
    """Admin usage-tile payload. ``total_bytes`` excludes reserved
    internal keys (health probes, in-flight temp files) so the
    number is user-visible consumption, not raw on-disk bytes.
    ``truncated`` flags when the backend's walk hit its per-call
    object cap — admin UIs should render an "N+ objects"
    indicator rather than an exact count."""

    backend_type: str
    total_bytes: int
    object_count: int
    reserved_keys_excluded: int = 0
    truncated: bool = False


@router.get("/object-storage-usage", response_model=ObjectStorageUsageResponse)
def object_storage_usage(
    _admin: AuthUser = Depends(require_system_admin),
) -> ObjectStorageUsageResponse:
    """Return the configured backend's total footprint. Admin-only.
    Implementations fail-safe on backend errors (empty response)
    rather than 500ing — the health tile is where operators diagnose
    unreachable backends."""
    global _STORAGE_USAGE_CACHE
    try:
        from backend.modules.object_storage import get_object_storage

        backend = get_object_storage()
        backend_key = id(backend)
        now = time.monotonic()
        with _STORAGE_USAGE_CACHE_LOCK:
            cached = _STORAGE_USAGE_CACHE
            if cached is not None and cached[0] == backend_key and now < cached[1]:
                return cached[2]
        usage = backend.usage()
    except Exception as e:
        # Construction failure (e.g. S3 backend without boto3)
        # surfaces as a zero-usage payload with the type name so
        # the admin tile stays renderable. This mirrors the
        # object_storage health-check behavior.
        return ObjectStorageUsageResponse(
            backend_type=f"error:{type(e).__name__}",
            total_bytes=0,
            object_count=0,
        )
    response = ObjectStorageUsageResponse(
        backend_type=usage.backend_type,
        total_bytes=usage.total_bytes,
        object_count=usage.object_count,
        reserved_keys_excluded=usage.reserved_keys_excluded,
        truncated=usage.truncated,
    )
    with _STORAGE_USAGE_CACHE_LOCK:
        _STORAGE_USAGE_CACHE = (
            backend_key,
            time.monotonic() + _STORAGE_USAGE_CACHE_TTL_SECONDS,
            response,
        )
    return response


def _count_model(model: type) -> int:
    """Run a SELECT count(*) on a SQLModel class. Returns 0 on any failure.

    Uses the SQLAlchemy ORM rather than raw SQL so the query is safe by
    construction and the value passes SAST scans without suppressions.
    """
    try:
        with get_session() as session:
            stmt = select(func.count()).select_from(model)
            return int(session.execute(stmt).scalar() or 0)
    except Exception:
        return 0


def _count_active_documents() -> int:
    """Count non-soft-deleted documents."""
    try:
        with get_session() as session:
            stmt = (
                select(func.count()).select_from(Document).where(Document.deleted_at.is_(None))  # type: ignore[union-attr]
            )
            return int(session.execute(stmt).scalar() or 0)
    except Exception:
        return 0


def _count_deleted_documents() -> int:
    """Count soft-deleted documents awaiting retention purge."""
    try:
        with get_session() as session:
            stmt = (
                select(func.count()).select_from(Document).where(Document.deleted_at.is_not(None))  # type: ignore[union-attr]
            )
            return int(session.execute(stmt).scalar() or 0)
    except Exception:
        return 0


def _count_recent_auth_rejections() -> int:
    """Count failed sign-in attempts in the last 24 hours.

    Powers the admin dashboard's "rejected sign-ins" needs-attention
    tile. Sums every event_type from the auth_failures audit
    category — login.failure (local password) and auth.oidc.rejected
    (every OIDC gate)."""
    from datetime import datetime, timedelta, timezone

    try:
        from sqlmodel import col

        from backend.api.admin.audit import AUDIT_CATEGORIES

        with get_session() as session:
            cutoff = datetime.now(timezone.utc) - timedelta(hours=24)
            stmt = (
                select(func.count())
                .select_from(AuditLog)
                .where(
                    col(AuditLog.event_type).in_(AUDIT_CATEGORIES["auth_failures"]),
                    col(AuditLog.created_at) >= cutoff,
                )
            )
            return int(session.execute(stmt).scalar() or 0)
    except Exception:
        return 0


@router.get("/health", response_model=SystemHealthResponse)
def system_health(
    _admin: AuthUser = Depends(require_system_admin),
) -> SystemHealthResponse:
    """Return a snapshot of system health for the admin UI.

    Blocking dependency probes and database counts run in the request thread
    pool, keeping the async server available to other dashboard requests.
    """
    checks = [_check_database(), _check_redis(), _check_object_storage()]
    if settings.opensearch_enabled:
        checks.append(_check_opensearch())

    counters = {
        "users": _count_model(User),
        "projects": _count_model(Project),
        "documents_active": _count_active_documents(),
        "documents_deleted": _count_deleted_documents(),
        "audit_events_total": _count_model(AuditLog),
        "token_usage_rows": _count_model(TokenUsage),
        "auth_rejections_24h": _count_recent_auth_rejections(),
    }

    return SystemHealthResponse(
        app_name=settings.app_name,
        uptime_seconds=time.monotonic() - _PROCESS_START,
        debug=settings.debug,
        log_format=settings.log_format,
        sentry_enabled=bool(settings.sentry_dsn),
        metrics_enabled=settings.metrics_enabled,
        checks=checks,
        counters=counters,
    )
