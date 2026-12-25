"""Delete organization export archives once they expire.

A finished archive is deleted when its download window closes. A failed or
cancelled run's prefix is also cleared once its worker is certainly gone,
which reclaims an upload a worker made before it died. ``expired_at`` records
that a run's storage has been reclaimed, so each run is cleaned exactly once.
"""

from __future__ import annotations

import logging

from sqlalchemy import or_
from sqlmodel import Session, col, select

from backend.core.middleware.tenant_context import tenant_scope
from backend.models.base import utcnow
from backend.models.tenants.data_exports import TenantDataExport
from backend.modules.tenants.data_export_run_kind import TENANT_DATA_EXPORT_RUN_KIND

logger = logging.getLogger(__name__)

#: How long after an unsuccessful run ends its prefix is cleared: past the
#: lease's reclaim grace, so no worker of that run can still be uploading.
_UNPUBLISHED_GRACE = (
    TENANT_DATA_EXPORT_RUN_KIND.lease_ttl + TENANT_DATA_EXPORT_RUN_KIND.reclaim_grace
)


def _clear_prefix(run: TenantDataExport) -> None:
    from backend.modules.object_storage import ObjectNotFoundError, get_object_storage
    from backend.workers.tenant_data_exports import archive_prefix

    with tenant_scope(run.tenant_id):
        storage = get_object_storage()
        prefix = archive_prefix(run.id)
        keys = list(storage.list(prefix))
        if run.archive_key and run.archive_key not in keys:
            keys.append(run.archive_key)
        for key in keys:
            # Only objects this run minted under its own prefix are ever
            # deleted, whatever the row records.
            if not key.startswith(prefix):
                logger.error("organization export %s recorded a foreign key %s", run.id, key)
                continue
            try:
                storage.delete(key)
            except ObjectNotFoundError:
                continue


def expire_data_exports(session: Session, *, limit: int = 100) -> int:
    """Reclaim the storage of expired and unsuccessful exports. Commits."""

    now = utcnow()
    runs = session.exec(
        select(TenantDataExport)
        .where(col(TenantDataExport.expired_at).is_(None))
        .where(
            or_(
                (col(TenantDataExport.status) == "completed")
                & (col(TenantDataExport.expires_at) <= now),
                col(TenantDataExport.status).in_(("failed", "cancelled"))
                & (col(TenantDataExport.completed_at) <= now - _UNPUBLISHED_GRACE),
            )
        )
        .order_by(col(TenantDataExport.updated_at))
        .limit(limit)
        .with_for_update(skip_locked=True)
    ).all()
    reclaimed = 0
    for run in runs:
        try:
            _clear_prefix(run)
        except Exception:  # noqa: BLE001 - one bad object must not stall the rest
            logger.exception("Organization export %s storage could not be reclaimed", run.id)
            run.updated_at = now
            session.add(run)
            continue
        run.archive_key = None
        run.expired_at = now
        session.add(run)
        reclaimed += 1
    session.commit()
    return reclaimed


def run_scheduled_data_export_expiry(session: Session) -> dict[str, int]:
    return {"reclaimed": expire_data_exports(session)}


__all__ = ["expire_data_exports", "run_scheduled_data_export_expiry"]
