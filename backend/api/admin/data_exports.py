"""Self-serve export of everything an organization stores in Lodge.

Every route works on the caller's own organization, read from their signed-in
identity. No route takes an organization id, so an administrator can never
name another organization's export. The archive is built by a background
worker; these routes start it, report it, cancel it and issue a short-lived
download link to an administrator of the same organization.
"""

from __future__ import annotations

import asyncio
import logging
import tempfile
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from typing import IO, Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlmodel import Session

from backend.api.auth.tenant_capabilities import has_tenant_capability, require_tenant_capability
from backend.core.auth.base import AuthUser
from backend.core.db.session import get_session
from backend.core.middleware.resource_metering import admit_request
from backend.core.middleware.tenant_context import set_request_tenant_id, tenant_scope
from backend.core.ops.audit_log import record_event
from backend.models.tenants.data_exports import (
    TENANT_DATA_EXPORT_STATUSES,
    TenantDataExport,
    TenantDataExportRead,
)
from backend.modules.library.transfers.blob_stream import CHUNK_BYTES
from backend.modules.object_storage import ObjectNotFoundError, get_object_storage
from backend.modules.object_storage.read_bindings import BlobViewerUnavailable, viewer_binding_scope
from backend.modules.object_storage.signing import InvalidTokenError
from backend.modules.tenants.data_export_run_kind import TENANT_DATA_EXPORT_RUN_KIND
from backend.modules.tenants.data_export_runs import (
    EXPORT_RETENTION,
    data_export_read,
    enqueue_data_export,
    is_downloadable,
    list_data_exports,
    request_data_export_cancellation,
    tenant_data_export,
)
from backend.modules.tenants.data_export_tokens import (
    issue_data_export_download_url,
    verify_data_export_download_token,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/admin/data-exports", tags=["admin", "data-export"])
download_router = APIRouter(prefix="/data-export-downloads", tags=["admin", "data-export"])

_NOT_FOUND = "Export not found"


class DataExportList(BaseModel):
    exports: list[TenantDataExportRead]
    retention_days: int


class DataExportStarted(BaseModel):
    export: TenantDataExportRead
    created: bool


class DataExportLink(BaseModel):
    url: str
    expires_in_seconds: int


def _own_tenant(user: AuthUser) -> uuid.UUID:
    """The caller's own organization, or 403 for a principal without one."""

    if user.tenant_id is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Data exports are available to an organization's own administrators",
        )
    return uuid.UUID(str(user.tenant_id))


def _actor_id(user: AuthUser) -> uuid.UUID:
    return uuid.UUID(str(user.user_id))


def _audit(
    session: Session, user: AuthUser, event: str, export_id: uuid.UUID, tenant_id: uuid.UUID
) -> None:
    record_event(
        session=session,
        event_type=event,
        actor=user,
        target_type="tenant_data_export",
        target_id=str(export_id),
        details={"tenant_id": str(tenant_id)},
        required=True,
    )


def _export_or_404(
    session: Session, tenant_id: uuid.UUID, export_id: uuid.UUID
) -> TenantDataExport:
    run = tenant_data_export(session, tenant_id=tenant_id, export_id=export_id)
    if run is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=_NOT_FOUND)
    return run


@router.get("", response_model=DataExportList)
def list_organization_exports(
    user: AuthUser = Depends(require_tenant_capability("tenant.administer")),
) -> DataExportList:
    tenant_id = _own_tenant(user)
    with get_session() as session:
        runs = list_data_exports(session, tenant_id=tenant_id)
        return DataExportList(
            exports=[data_export_read(run) for run in runs],
            retention_days=EXPORT_RETENTION.days,
        )


@router.post("", response_model=DataExportStarted, status_code=status.HTTP_202_ACCEPTED)
def start_organization_export(
    user: AuthUser = Depends(require_tenant_capability("tenant.administer")),
) -> DataExportStarted:
    """Start an export, or return the one already running for the organization."""

    tenant_id = _own_tenant(user)
    with get_session() as session:
        run, created = enqueue_data_export(session, tenant_id=tenant_id, actor_id=_actor_id(user))
        if created:
            _audit(session, user, "tenant.data_export.requested", run.id, tenant_id)
        session.commit()
        session.refresh(run)
        read = data_export_read(run)
    if created:
        try:
            TENANT_DATA_EXPORT_RUN_KIND.dispatch(run_id=read.id, project_branch_id=None)
        except Exception:  # noqa: BLE001 - recovery re-offers a queued run
            logger.exception("Organization export %s was not offered; recovery will", read.id)
    return DataExportStarted(export=read, created=created)


@router.post("/{export_id}/cancel", response_model=TenantDataExportRead)
def cancel_organization_export(
    export_id: uuid.UUID,
    user: AuthUser = Depends(require_tenant_capability("tenant.administer")),
) -> TenantDataExportRead:
    tenant_id = _own_tenant(user)
    with get_session() as session:
        run = _export_or_404(session, tenant_id, export_id)
        if run.status in TENANT_DATA_EXPORT_STATUSES.terminal:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT, detail="This export has already finished"
            )
        run = request_data_export_cancellation(session, run=run, actor_id=_actor_id(user))
        _audit(session, user, "tenant.data_export.cancelled", run.id, tenant_id)
        session.commit()
        session.refresh(run)
        return data_export_read(run)


@router.post("/{export_id}/download-link", response_model=DataExportLink)
def issue_organization_export_link(
    export_id: uuid.UUID,
    user: AuthUser = Depends(require_tenant_capability("tenant.administer")),
) -> DataExportLink:
    tenant_id = _own_tenant(user)
    with get_session() as session:
        run = _export_or_404(session, tenant_id, export_id)
        if not is_downloadable(run) or run.archive_key is None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="This export is not available to download",
            )
        key = run.archive_key
    url, ttl = issue_data_export_download_url(
        export_id=export_id, tenant_id=tenant_id, key=key, user=user
    )
    return DataExportLink(url=url, expires_in_seconds=ttl)


@dataclass(frozen=True)
class _Grant:
    tenant_id: uuid.UUID
    key: str
    filename: str


def _redeem(claims: dict[str, Any]) -> _Grant:
    """Restore the administrator the link was issued to and re-check everything.

    Raises ``LookupError`` for any mismatch; the route answers all of them
    with the same 404 so a token reveals nothing about why it failed.
    """

    export_id = uuid.UUID(claims["export_id"])
    tenant_id = uuid.UUID(claims["tenant_id"])
    key = claims["key"]
    if not isinstance(key, str):
        raise LookupError("invalid key")
    with viewer_binding_scope(claims["binding"]) as user:
        if user.tenant_id is None or uuid.UUID(str(user.tenant_id)) != tenant_id:
            raise LookupError("administrator moved organization")
        if not has_tenant_capability(user, "tenant.administer", tenant_id=tenant_id):
            raise LookupError("administrator access revoked")
        with get_session() as session:
            run = tenant_data_export(session, tenant_id=tenant_id, export_id=export_id)
            if run is None or not is_downloadable(run) or run.archive_key != key:
                raise LookupError("export is not downloadable")
            filename = f"organization-export-{run.created_at:%Y-%m-%d}.zip"
            _audit(session, user, "tenant.data_export.downloaded", export_id, tenant_id)
    return _Grant(tenant_id=tenant_id, key=key, filename=filename)


def _open_archive(grant: _Grant) -> Iterator[bytes]:
    """Stream the archive object without holding it in memory or on disk.

    Objects stored with an older encryption envelope can only be decrypted
    whole, so those are staged to a temporary file first.
    """

    with tenant_scope(grant.tenant_id):
        storage = get_object_storage()
        try:
            reader = storage.range_reader(grant.key)
            size = reader.size
        except NotImplementedError:
            spool: IO[bytes] = tempfile.TemporaryFile("w+b")
            try:
                storage.download_to(grant.key, spool)
            except BaseException:
                spool.close()
                raise
            spool.seek(0)
            return _spooled_chunks(spool)
    return _ranged_chunks(grant.tenant_id, reader, size)


def _ranged_chunks(tenant_id: uuid.UUID, reader: Any, size: int) -> Iterator[bytes]:
    offset = 0
    while offset < size:
        with tenant_scope(tenant_id):
            chunk = reader.read(offset, min(CHUNK_BYTES, size - offset))
        if not chunk:
            raise IOError("The archive ended early")
        offset += len(chunk)
        yield chunk


def _spooled_chunks(spool: IO[bytes]) -> Iterator[bytes]:
    try:
        while chunk := spool.read(CHUNK_BYTES):
            yield chunk
    finally:
        spool.close()


@download_router.get("/{token}")
async def download_organization_export(token: str, request: Request) -> StreamingResponse:
    try:
        claims = verify_data_export_download_token(token)
        grant = await asyncio.to_thread(lambda: _redeem(claims))
        set_request_tenant_id(request, grant.tenant_id)
        await admit_request(request)
        chunks = await asyncio.to_thread(_open_archive, grant)
    except (
        InvalidTokenError,
        BlobViewerUnavailable,
        ObjectNotFoundError,
        LookupError,
        ValueError,
        TypeError,
    ) as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=_NOT_FOUND) from exc
    return StreamingResponse(
        chunks,
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{grant.filename}"',
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


__all__ = ["download_router", "router"]
