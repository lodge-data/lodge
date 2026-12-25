"""Tenant admin route domain."""

from __future__ import annotations

import io
import logging
import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import StreamingResponse
from sqlmodel import SQLModel

from backend.api.auth import require_system_admin
from backend.api.deps import get_session
from backend.core.auth.base import AuthUser
from backend.enterprise.api.admin_tenants.common import _actor_or_none
from backend.enterprise.entitlements import require_enterprise_admin_entitlement
from backend.models.events.domain_events import DomainEvent
from backend.modules.events.bus import publish_and_persist
from backend.modules.tenants.lifecycle import (
    ExportBundle,
    PurgeResult,
    TenantNotPurgeableError,
    build_tenant_zip_bytes,
    export_tenant_data,
)
from backend.modules.tenants.organization_purge import (
    PurgeInProgressError,
    purge_organization,
)

logger = logging.getLogger(__name__)

# Enterprise-plan gate: every route in this router 403s on a
# Business deployment (see backend.enterprise.entitlements).
router = APIRouter(dependencies=[Depends(require_enterprise_admin_entitlement)])


class _TableExportRead(SQLModel):
    """Per-table block in the export bundle."""

    table: str
    row_count: int
    truncated: bool
    rows: list[dict]


class _ExportBundleRead(SQLModel):
    """Full export response."""

    tenant_id: str
    generated_at: str
    tables: list[_TableExportRead]


class _PurgeResultRead(SQLModel):
    """Response of the purge endpoint."""

    tenant_id: str
    deleted_per_table: dict[str, int]
    total_rows_deleted: int


def _bundle_to_read(b: ExportBundle) -> _ExportBundleRead:
    return _ExportBundleRead(
        tenant_id=b.tenant_id,
        generated_at=b.generated_at,
        tables=[
            _TableExportRead(
                table=t.table,
                row_count=t.row_count,
                truncated=t.truncated,
                rows=t.rows,
            )
            for t in b.tables
        ],
    )


def _purge_to_read(p: PurgeResult) -> _PurgeResultRead:
    return _PurgeResultRead(
        tenant_id=p.tenant_id,
        deleted_per_table=p.deleted_per_table,
        total_rows_deleted=p.total_rows_deleted,
    )


@router.get(
    "/{tenant_id}/export",
    response_model=_ExportBundleRead,
)
def export_tenant_endpoint(
    tenant_id: uuid.UUID,
    _admin: AuthUser = Depends(require_system_admin),
) -> _ExportBundleRead:
    """Build and return a JSON bundle of every tenant-scoped row.

    Works on tenants in any status (active / suspended / deleted)
    — operators may need to export an active tenant for a
    compliance request, or a soft-deleted one before purge.
    Truly-nonexistent UUIDs return an empty-but-shaped bundle
    (no rows in any table) rather than 404, so a tooling caller
    that expects a bundle can rely on the shape; the consumer
    detects "tenant doesn't exist" via the empty ``tenants``
    table block.

    Emits a ``tenant.exported`` DomainEvent so a complete dump of a
    tenant's data can never happen without a record. Without this,
    a malicious admin could exfiltrate every row of any tenant
    (including credentials in tenant_secrets ciphertext form) with
    zero audit trail. /security review caught the gap.
    """
    actor_id = _actor_or_none(_admin)
    with get_session() as session:
        bundle = export_tenant_data(session, tenant_id)
        publish_and_persist(
            session,
            DomainEvent(
                verb="tenant.exported",
                actor_id=actor_id,
                # tenant_id=None for the same reason as
                # tenant.purged: the audit row is the record of
                # the system-level admin action, not a tenant-
                # scoped event. Survives any future purge of the
                # exported tenant (the trail outlives the data).
                tenant_id=None,
                payload={
                    "tenant_id": str(tenant_id),
                    "table_count": len(bundle.tables),
                    "any_truncated": any(t.truncated for t in bundle.tables),
                },
            ),
        )
        session.commit()
        return _bundle_to_read(bundle)


@router.get("/{tenant_id}/export-archive")
def export_tenant_archive(
    tenant_id: uuid.UUID,
    _admin: AuthUser = Depends(require_system_admin),
) -> StreamingResponse:
    """Download a full tenant export as a ZIP archive.

    Returns the same data as ``GET /{tenant_id}/export`` but packaged
    as a ZIP file with one JSON file per table, suitable for offline
    storage or compliance archival. The archive can be inspected with
    any ZIP tool without running the API.

    Archive layout::

        manifest.json        — generated_at, tenant_id, table listing
        tenant.json          — tenant row (name, slug, status, settings)
        users.json           — all users
        projects.json        — all projects
        <table>.json         — one file per remaining tenant-scoped table

    Emits ``tenant.archive.exported`` to the audit log (distinct from
    ``tenant.exported`` on the JSON endpoint so ops tooling can filter
    download-type in audit queries).

    The archive is built in memory before streaming. For tenants with
    very large datasets (millions of rows), use the JSON endpoint with
    a reduced ``max_rows_per_table`` instead.
    """
    actor_id = _actor_or_none(_admin)
    with get_session() as session:
        bundle = export_tenant_data(session, tenant_id)
        publish_and_persist(
            session,
            DomainEvent(
                verb="tenant.archive.exported",
                actor_id=actor_id,
                tenant_id=None,
                payload={
                    "tenant_id": str(tenant_id),
                    "table_count": len(bundle.tables),
                    "any_truncated": any(t.truncated for t in bundle.tables),
                },
            ),
        )
        session.commit()

    # Single source of truth for the on-disk layout of a tenant
    # export — shared with the L07 encrypted-export runner so the
    # manifest schema can never drift between the two surfaces.
    buf = io.BytesIO(build_tenant_zip_bytes(bundle))

    buf.seek(0)
    safe_id = str(tenant_id).replace("-", "")[:12]
    filename = f"tenant-export-{safe_id}-{bundle.generated_at[:10]}.zip"
    return StreamingResponse(
        buf,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post(
    "/{tenant_id}/purge",
    response_model=_PurgeResultRead,
)
def purge_tenant_endpoint(
    tenant_id: uuid.UUID,
    _admin: AuthUser = Depends(require_system_admin),
) -> _PurgeResultRead:
    """Remove a soft-deleted tenant's stored files, tables and every row, then
    the tenant row itself (``purge_organization``).

    Pre-condition: tenant must already be soft-deleted
    (status='deleted'). Returns 409 otherwise, and 409 while another purge
    of the same tenant is running. Returns 404 for unknown tenants (matches
    the rest of the router's anti-enumeration posture).

    Does NOT take an X-Confirm-Purge header or similar; the API
    consumer is admin-only by design and the soft-delete
    precondition serves the same "are you sure" purpose more
    durably (a re-fetch can verify status='deleted' before
    purge).
    """
    actor_id = _actor_or_none(_admin)
    with get_session() as session:
        try:
            result = purge_organization(session, tenant_id, actor_id=actor_id)
        except TenantNotPurgeableError as exc:
            # Missing returns 404, wrong status 409; the service raises one
            # error type for both, told apart by its message.
            if "not found" in str(exc):
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=str(exc),
                ) from exc
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=str(exc),
            ) from exc
        except PurgeInProgressError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
        return _purge_to_read(result)
