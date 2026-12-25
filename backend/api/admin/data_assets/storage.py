"""Admin storage footprint report.

Per-project view of storage pressure across source documents,
datatables, and editable document workspaces. Returns logical counts
plus exact byte totals for domains that already persist byte counters
so admins can see where volume is concentrated without running psql.

Scope notes:
  - ``known_bytes`` is deliberately conservative: it includes
    DataTableStats, editable document workspace blobs, and workspace
    attachments. Legacy source Document blobs
    are still represented by chunk counts until source byte sizes are
    persisted on Document rows.
  - Archived rows are included in the counts because storage stays
    consumed until retention purge runs. An ``include_archived=False``
    variant could land later if someone wants to see "live" only.
"""

from __future__ import annotations

import uuid
from typing import Optional

import sqlalchemy as sa
from fastapi import APIRouter, Depends, status
from pydantic import BaseModel

from backend.api.auth import is_system_admin_request
from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import caller_tenant_scope, get_session
from backend.config import settings
from backend.core.auth.base import AuthUser

router = APIRouter(prefix="/admin", tags=["admin", "storage"])


class StorageFootprintRow(BaseModel):
    project_id: uuid.UUID
    project_name: Optional[str]
    document_count: int
    document_chunks: int
    datatable_count: int
    datatable_rows: int
    datatable_bytes: int
    document_workspace_bytes: int
    document_attachment_bytes: int
    known_bytes: int


class StorageFootprintResponse(BaseModel):
    rows: list[StorageFootprintRow]
    # Deployment-level facts: present for a system admin, null for a tenant caller.
    object_storage_backend: Optional[str] = None
    object_storage_encryption_configured: Optional[bool] = None


@router.get(
    "/storage-footprint",
    response_model=StorageFootprintResponse,
    status_code=status.HTTP_200_OK,
)
def get_storage_footprint(
    admin: AuthUser = Depends(require_tenant_capability("tenant.asset.manage")),
) -> StorageFootprintResponse:
    """Per-project logical counts plus exact tracked byte totals.

    A system admin sees every project plus the deployment's storage backend
    facts. Every other caller sees only their own tenant's projects (every
    aggregate is confined to those project ids), nothing when no tenant
    resolves, and no deployment-level fields.

    The output is tiny (one row per project), so each aggregate stays
    simple and is merged in Python instead of forcing a FULL OUTER JOIN
    across unrelated storage domains.
    """
    system_admin = is_system_admin_request(admin)
    if not system_admin and caller_tenant_scope(admin) is None:
        return StorageFootprintResponse(rows=[])
    with get_session() as session:
        # The database function checks tenant.asset.manage itself and returns
        # only counts and bytes, so the report does not depend on the caller
        # reading each project. A system admin gets every tenant's projects,
        # everyone else the stamped tenant's.
        stored = session.execute(
            sa.text("SELECT * FROM public.lodge_admin_storage_footprint()")
        ).all()
    rows = [
        StorageFootprintRow(
            project_id=r.project_id,
            project_name=r.project_name,
            document_count=int(r.document_count),
            document_chunks=int(r.document_chunks),
            datatable_count=int(r.datatable_count),
            datatable_rows=int(r.datatable_rows),
            datatable_bytes=int(r.datatable_bytes),
            document_workspace_bytes=int(r.document_workspace_bytes),
            document_attachment_bytes=int(r.document_attachment_bytes),
            known_bytes=int(
                r.datatable_bytes + r.document_workspace_bytes + r.document_attachment_bytes
            ),
        )
        for r in stored
    ]
    # Sort exact byte totals first, then logical size for older
    # source-document-heavy projects that do not persist blob size yet.
    rows.sort(
        key=lambda r: (
            -r.known_bytes,
            -(r.document_chunks + r.datatable_rows),
            -r.document_count,
        )
    )
    if not system_admin:
        return StorageFootprintResponse(rows=rows)
    return StorageFootprintResponse(
        rows=rows,
        object_storage_backend=settings.object_storage_backend,
        object_storage_encryption_configured=bool(
            (settings.object_storage_encryption_key or "").strip()
        ),
    )
