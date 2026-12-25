"""Tenant admin route domain."""

from __future__ import annotations

import io
import logging
import uuid
from typing import Optional

from croniter import croniter  # type: ignore[import-untyped]
from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import StreamingResponse
from sqlmodel import select

from backend.api.auth import require_system_admin
from backend.api.deps import get_session
from backend.config import settings
from backend.core.auth.base import AuthUser
from backend.enterprise.api.admin_tenants.common import _actor_or_none
from backend.enterprise.entitlements import require_enterprise_admin_entitlement
from backend.models.events.domain_events import DomainEvent
from backend.models.tenants.export_schedules import (
    TenantExportSchedule,
    TenantExportScheduleRead,
    TenantExportScheduleUpdate,
)
from backend.models.tenants.exports import (
    SOURCE_MANUAL as tenant_export_source_manual,
)
from backend.models.tenants.exports import (
    TenantExport,
    TenantExportRead,
)
from backend.modules.events.bus import publish_and_persist
from backend.modules.tenants.export_runner import (
    TenantExportError,
    read_export_bytes,
    run_export,
)
from backend.modules.tenants.export_validator import (
    ValidationReport,
    validate_archive,
)

logger = logging.getLogger(__name__)

# Enterprise-plan gate: every route in this router 403s on a
# Business deployment (see backend.enterprise.entitlements).
router = APIRouter(dependencies=[Depends(require_enterprise_admin_entitlement)])


@router.get(
    "/{tenant_id}/export-schedule",
    response_model=Optional[TenantExportScheduleRead],
)
def get_tenant_export_schedule(
    tenant_id: uuid.UUID,
    _admin: AuthUser = Depends(require_system_admin),
) -> Optional[TenantExportScheduleRead]:
    """Read the per-tenant export schedule. Returns 200 with the
    schedule body, or 200 with ``null`` when no schedule is
    configured for this tenant."""
    with get_session() as session:
        row = session.scalars(
            select(TenantExportSchedule).where(TenantExportSchedule.tenant_id == tenant_id)
        ).one_or_none()
        if row is None:
            return None
        return TenantExportScheduleRead.model_validate(row)


@router.put(
    "/{tenant_id}/export-schedule",
    response_model=TenantExportScheduleRead,
)
def upsert_tenant_export_schedule(
    tenant_id: uuid.UUID,
    body: TenantExportScheduleUpdate,
    _admin: AuthUser = Depends(require_system_admin),
) -> TenantExportScheduleRead:
    """Create or update the per-tenant export schedule."""
    # Validate cron string up front so a bad string surfaces as
    # 400 rather than a future tick logging a parse error.
    try:
        croniter(body.cron)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"invalid cron expression: {exc}",
        ) from exc
    if body.retention_days > settings.tenant_export_max_retention_days:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"retention_days exceeds the configured cap of "
                f"{settings.tenant_export_max_retention_days}"
            ),
        )
    actor_id = _actor_or_none(_admin)
    with get_session() as session:
        row = session.scalars(
            select(TenantExportSchedule).where(TenantExportSchedule.tenant_id == tenant_id)
        ).one_or_none()
        if row is None:
            row = TenantExportSchedule(
                tenant_id=tenant_id,
                enabled=body.enabled,
                cron=body.cron,
                retention_days=body.retention_days,
                updated_by=actor_id,
            )
        else:
            row.enabled = body.enabled
            row.cron = body.cron
            row.retention_days = body.retention_days
            row.updated_by = actor_id
        session.add(row)
        publish_and_persist(
            session,
            DomainEvent(
                verb="tenant_export.schedule.upserted",
                actor_id=actor_id,
                tenant_id=None,
                payload={
                    "tenant_id": str(tenant_id),
                    "enabled": body.enabled,
                    "cron": body.cron,
                    "retention_days": body.retention_days,
                },
            ),
        )
        session.commit()
        session.refresh(row)
        return TenantExportScheduleRead.model_validate(row)


@router.delete(
    "/{tenant_id}/export-schedule",
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_tenant_export_schedule(
    tenant_id: uuid.UUID,
    _admin: AuthUser = Depends(require_system_admin),
) -> None:
    """Remove the per-tenant export schedule. Past export rows
    are NOT deleted — operators see them via the list endpoint
    until retention or an explicit purge collects them."""
    actor_id = _actor_or_none(_admin)
    with get_session() as session:
        row = session.scalars(
            select(TenantExportSchedule).where(TenantExportSchedule.tenant_id == tenant_id)
        ).one_or_none()
        if row is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="no export schedule for this tenant",
            )
        session.delete(row)
        publish_and_persist(
            session,
            DomainEvent(
                verb="tenant_export.schedule.deleted",
                actor_id=actor_id,
                tenant_id=None,
                payload={"tenant_id": str(tenant_id)},
            ),
        )
        session.commit()


@router.get(
    "/{tenant_id}/exports",
    response_model=list[TenantExportRead],
)
def list_tenant_exports(
    tenant_id: uuid.UUID,
    _admin: AuthUser = Depends(require_system_admin),
) -> list[TenantExportRead]:
    """List the most recent 50 exports for this tenant, newest
    first. Both manual and scheduled runs are surfaced."""
    with get_session() as session:
        rows = session.scalars(
            select(TenantExport)
            .where(TenantExport.tenant_id == tenant_id)
            .order_by(TenantExport.started_at.desc())  # type: ignore[attr-defined]
            .limit(50)
        ).all()
        return [TenantExportRead.model_validate(r) for r in rows]


@router.post(
    "/{tenant_id}/exports/run-now",
    response_model=TenantExportRead,
    status_code=status.HTTP_201_CREATED,
)
def run_tenant_export_now(
    tenant_id: uuid.UUID,
    _admin: AuthUser = Depends(require_system_admin),
) -> TenantExportRead:
    """Trigger a one-off export immediately. Always source=manual
    so the audit trail distinguishes operator-driven runs from
    schedule-driven ones."""
    actor_id = _actor_or_none(_admin)
    with get_session() as session:
        try:
            row = run_export(
                session,
                tenant_id,
                actor_user_id=actor_id,
                source=tenant_export_source_manual,
            )
        except TenantExportError as exc:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=str(exc),
            ) from exc
        publish_and_persist(
            session,
            DomainEvent(
                verb="tenant_export.run_now",
                actor_id=actor_id,
                tenant_id=None,
                payload={
                    "tenant_id": str(tenant_id),
                    "export_id": str(row.id),
                    "status": row.status,
                },
            ),
        )
        session.commit()
        session.refresh(row)
        return TenantExportRead.model_validate(row)


@router.get("/{tenant_id}/exports/{export_id}/download")
def download_tenant_export(
    tenant_id: uuid.UUID,
    export_id: uuid.UUID,
    _admin: AuthUser = Depends(require_system_admin),
) -> StreamingResponse:
    """Stream the encrypted export bytes back to the operator.

    Lodge does NOT decrypt before serving — the operator
    decrypts client-side using the same Fernet key Lodge used
    for encryption. That way a misconfigured Lodge instance
    can't accidentally hand out plaintext, and the encrypted
    bytes are independent of which storage backend Lodge writes
    to.
    """
    with get_session() as session:
        row = session.scalars(
            select(TenantExport)
            .where(TenantExport.id == export_id)
            .where(TenantExport.tenant_id == tenant_id)
        ).one_or_none()
        if row is None or row.status != "success" or not row.storage_key:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="export not found or not yet successful",
            )
        try:
            data = read_export_bytes(row)
        except Exception as exc:  # noqa: BLE001
            logger.exception("download failed for export %s", export_id)
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"could not read export: {type(exc).__name__}",
            ) from exc
        publish_and_persist(
            session,
            DomainEvent(
                verb="tenant_export.downloaded",
                actor_id=_actor_or_none(_admin),
                tenant_id=None,
                payload={
                    "tenant_id": str(tenant_id),
                    "export_id": str(export_id),
                    "size_bytes": len(data),
                    "encryption_key_fingerprint": row.encryption_key_fingerprint,
                },
            ),
        )
        session.commit()

    safe_id = str(tenant_id).replace("-", "")[:12]
    stamp = row.started_at.strftime("%Y%m%d-%H%M%S") if row.started_at else "unknown"
    filename = f"tenant-export-{safe_id}-{stamp}.zip.fernet"
    return StreamingResponse(
        io.BytesIO(data),
        media_type="application/octet-stream",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


# ---------------------------------------------------------------------------
# L08: validate that a stored archive can still be restored
# ---------------------------------------------------------------------------


@router.post(
    "/{tenant_id}/exports/{export_id}/validate",
    response_model=ValidationReport,
)
def validate_tenant_export_endpoint(
    tenant_id: uuid.UUID,
    export_id: uuid.UUID,
    _admin: AuthUser = Depends(require_system_admin),
) -> ValidationReport:
    """Run the L08 validation gates against an existing archive.

    Read-only: pulls the encrypted bytes from object storage and
    decrypts in-process with the configured
    ``LODGE_TENANT_EXPORT_ENCRYPTION_KEY``. The decrypted bytes
    NEVER touch disk or the response — only the structured
    validation report is returned.

    Why no key-in-request: an admin pasting the wrong key into a
    request body would surface in audit logs / proxy logs / browser
    history. The endpoint uses the configured key by design, which
    means it can only validate archives that were encrypted with
    the *current* key. For older archives, operators use the CLI
    with the matching historical key off-host.
    """
    if not settings.tenant_export_encryption_key:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=(
                "LODGE_TENANT_EXPORT_ENCRYPTION_KEY is empty; cannot "
                "validate archives without a configured key."
            ),
        )
    actor_id = _actor_or_none(_admin)
    with get_session() as session:
        row = session.scalars(
            select(TenantExport)
            .where(TenantExport.id == export_id)
            .where(TenantExport.tenant_id == tenant_id)
        ).one_or_none()
        if row is None or row.status != "success" or not row.storage_key:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="export not found or not yet successful",
            )
        try:
            encrypted = read_export_bytes(row)
        except Exception as exc:  # noqa: BLE001
            logger.exception("validate-read failed for export %s", export_id)
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"could not read export: {type(exc).__name__}",
            ) from exc

        report = validate_archive(encrypted, settings.tenant_export_encryption_key)
        publish_and_persist(
            session,
            DomainEvent(
                verb="tenant_export.validated",
                actor_id=actor_id,
                tenant_id=None,
                payload={
                    "tenant_id": str(tenant_id),
                    "export_id": str(export_id),
                    "passed": report.passed,
                    "failed_checks": [c.name for c in report.checks if not c.passed],
                },
            ),
        )
        session.commit()

    return report
