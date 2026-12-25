"""Object-storage gauge sampler.

Periodic complete ``storage_bytes`` snapshots for the deployment and each
active tenant. Tenant footprints include uploaded objects and all retained
Iceberg warehouse files. Incomplete scans retain the previous measurement;
they never become a misleading zero or a lower quota balance. Each scope is
listed independently, so an incomplete deployment walk does not stop the
tenant samples.

These samples reconcile the gauge storage admission reads
(``backend.modules.object_storage.capacity``): a listing runs without the
admission lock, and :func:`record_storage_sample` adds back the writes that
landed while it ran.

The sampler runs from a scheduled task (configured in
``scheduled_tasks.py``) and writes one row per tick. At a
30-minute cadence that's 48 rows/day per scope that
``aggregate_usage`` + ``latest_usage`` both serve cheaply.
"""

from __future__ import annotations

import logging
from typing import Optional
from uuid import UUID

from sqlmodel import Session, col, select

from backend.config import settings
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.tenants.tenants import Tenant
from backend.modules.object_storage.base import ObjectStorageBackend
from backend.modules.object_storage.capacity import record_storage_sample, storage_listing_started
from backend.modules.object_storage.factory import get_object_storage

logger = logging.getLogger(__name__)


def sample_storage_bytes(
    session: Session,
    *,
    backend: Optional[ObjectStorageBackend] = None,
) -> Optional[int]:
    """Read the configured object-storage backend's aggregate
    usage and write one ``storage_bytes`` gauge sample.

    Returns the recorded byte count, or ``None`` when the sample
    was skipped (metering disabled, backend unavailable, or
    usage probe failed).

    No-op when ``settings.metering_enabled=false`` so operators
    can leave the scheduled task enabled without recording rows
    until metering is opted into.

    ``backend`` is injectable for tests; production passes ``None``
    and the sampler resolves the configured factory.
    """
    if not settings.metering_enabled:
        return None

    if backend is None:
        try:
            backend = get_object_storage()
        except Exception as exc:  # noqa: BLE001 — fail-safe sampling
            logger.warning(
                "storage_bytes sample: backend factory failed (%s); skipping",
                exc,
            )
            return None

    recorded = _sample_deployment(session, backend)
    if settings.object_storage_tenant_scoped:
        # Each tenant is listed separately, so an incomplete deployment
        # listing (more objects than one walk covers) never stops them.
        tenant_ids = session.exec(select(Tenant.id).where(col(Tenant.deleted_at).is_(None))).all()
        for tenant_id in tenant_ids:
            _sample_tenant(session, backend, tenant_id)
    return recorded


def _sample_deployment(session: Session, backend: ObjectStorageBackend) -> Optional[int]:
    listed_at = storage_listing_started(session)
    try:
        usage = backend.usage(complete=True)
    except Exception as exc:  # noqa: BLE001 — fail-safe sampling
        logger.warning(
            "storage_bytes sample: backend.usage() raised (%s); skipping",
            exc,
        )
        return None

    if usage.truncated:
        logger.warning("Storage sample incomplete; retaining the last complete measurement")
        return None

    if usage.total_bytes < 0:
        # Defensive: backends should never report negative sizes.
        # If one ever did (corrupt FS metadata, S3 SDK bug), log
        # and skip rather than write a billing-poisoning row.
        logger.error(
            "storage_bytes sample: backend reported negative bytes (%d); refusing",
            usage.total_bytes,
        )
        return None

    recorded = record_storage_sample(
        session,
        scope=None,
        usage=usage,
        listed_at=listed_at,
        source="deployment_sample",
        extra={
            # Cap the backend-supplied label so a future
            # implementation that returns an unbounded string can't
            # bloat the JSONB row. Today the local + S3 backends
            # return short literals; this is defense-in-depth for
            # any future backend that wraps with composite labels.
            "backend_type": str(usage.backend_type)[:64],
            "reserved_keys_excluded": usage.reserved_keys_excluded,
            "truncated": usage.truncated,
        },
    )
    # Commit per scope: recording holds the scope's admission lock.
    session.commit()
    return recorded


def _sample_tenant(session: Session, backend: ObjectStorageBackend, tenant_id: UUID) -> None:
    listed_at = storage_listing_started(session)
    with tenant_scope(tenant_id):
        try:
            tenant_usage = backend.usage_for_prefix("", complete=True)
        except Exception:
            logger.exception("Tenant storage sample unavailable for %s", tenant_id)
            return
    if tenant_usage.truncated or tenant_usage.total_bytes < 0:
        logger.warning("Tenant storage sample incomplete for %s", tenant_id)
        return
    record_storage_sample(
        session,
        scope=tenant_id,
        usage=tenant_usage,
        listed_at=listed_at,
        source="tenant_sample",
    )
    session.commit()


__all__ = ["sample_storage_bytes"]
