"""Starter probes shipped with Lodge.

Three operationally-load-bearing checks:

- ``db_connectivity`` — ``SELECT 1`` against the api's primary
  database. If this fails, every Lodge surface is down.
- ``object_storage_health`` — calls the configured backend's
  ``health_check()``, which does a put + get + delete probe.
  If this fails, document uploads + downloads are down.
- ``realtime_reachable`` — HTTP HEAD against
  ``LODGE_REALTIME_URL``. If this fails, collaboration is down
  but the rest of Lodge keeps working.

Operators add new probes by importing
``register_probe`` from ``backend.modules.synthetic_probes`` and
calling it with their own check function.
"""

from __future__ import annotations

import logging
from typing import Optional
from urllib.parse import urlparse

import httpx
from sqlalchemy import text

from backend.config import settings
from backend.modules.synthetic_probes.registry import (
    ProbeResult,
    register_probe,
)

logger = logging.getLogger(__name__)


def _db_connectivity_probe() -> ProbeResult:
    """Ping the primary DB with ``SELECT 1``. Uses a short-lived
    engine (not the api's pool) so a wedged connection in the
    pool doesn't masquerade as a DB outage."""
    from sqlalchemy import create_engine

    try:
        engine = create_engine(
            settings.database_url,
            pool_pre_ping=True,
            connect_args={"connect_timeout": 5},
        )
    except Exception as exc:  # noqa: BLE001
        return ProbeResult(ok=False, error_text=f"engine init failed: {type(exc).__name__}")
    try:
        with engine.connect() as conn:
            row = conn.execute(text("SELECT 1")).first()
        if row is None or row[0] != 1:
            return ProbeResult(ok=False, error_text="SELECT 1 returned unexpected shape")
        return ProbeResult(ok=True)
    except Exception as exc:  # noqa: BLE001
        return ProbeResult(ok=False, error_text=f"connect failed: {type(exc).__name__}")
    finally:
        try:
            engine.dispose()
        except Exception:  # noqa: BLE001
            pass


def _object_storage_health_probe() -> ProbeResult:
    """Run the configured backend's health check (put + get +
    delete round trip on a reserved key). The local-FS backend's
    health check is cheap; S3 incurs three API calls per probe."""
    try:
        from backend.modules.object_storage.factory import get_object_storage
    except Exception as exc:  # noqa: BLE001
        return ProbeResult(
            ok=False,
            error_text=f"factory import failed: {type(exc).__name__}",
        )
    try:
        backend = get_object_storage()
    except Exception as exc:  # noqa: BLE001
        return ProbeResult(
            ok=False,
            error_text=f"backend init failed: {type(exc).__name__}",
        )
    try:
        report = backend.health_check()
    except Exception as exc:  # noqa: BLE001
        return ProbeResult(ok=False, error_text=f"health_check raised {type(exc).__name__}")
    if not report.writable:
        return ProbeResult(
            ok=False,
            error_text=report.error or "backend reports not writable",
        )
    return ProbeResult(ok=True)


def _realtime_reachable_probe(*, _url: Optional[str] = None) -> ProbeResult:
    """HTTP HEAD against the configured realtime URL. ``_url``
    is test-injection only; production reads
    ``settings.realtime_url``."""
    target = _url or getattr(settings, "realtime_url", "")
    if not target:
        return ProbeResult(
            ok=False,
            error_text="LODGE_REALTIME_URL is empty; cannot probe",
        )
    parsed = urlparse(target)
    # ws://host -> http://host/healthz, wss://host -> https://...
    scheme = "https" if parsed.scheme in ("wss", "https") else "http"
    netloc = parsed.netloc or parsed.path
    health_url = f"{scheme}://{netloc}/healthz"
    try:
        resp = httpx.get(health_url, timeout=5.0)
    except Exception as exc:  # noqa: BLE001
        return ProbeResult(
            ok=False,
            error_text=f"realtime unreachable: {type(exc).__name__}",
        )
    if resp.status_code != 200:
        return ProbeResult(
            ok=False,
            error_text=f"realtime healthz returned {resp.status_code}",
        )
    return ProbeResult(ok=True)


def register_starter_probes() -> None:
    """Register the three starter probes. Idempotent because the
    registry rejects re-registration — calling this from a
    second module-import path is fine; only the first call
    actually inserts."""
    from backend.modules.synthetic_probes.registry import _REGISTRY

    if "db_connectivity" not in _REGISTRY:
        register_probe("db_connectivity", _db_connectivity_probe)
    if "object_storage_health" not in _REGISTRY:
        register_probe("object_storage_health", _object_storage_health_probe)
    if "realtime_reachable" not in _REGISTRY:
        register_probe("realtime_reachable", _realtime_reachable_probe)


__all__ = ["register_starter_probes"]
