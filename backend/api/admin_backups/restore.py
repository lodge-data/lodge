"""Asset-level backup lookup and restore admin routes."""

from __future__ import annotations

import asyncio
import uuid

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel

import backend.core.ops.backup as backup_ops
from backend.api.auth import require_system_admin
from backend.api.deps import get_session
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import get_tenant_id
from backend.core.ops.audit_log import record_event

router = APIRouter()


class AssetLookupResponse(BaseModel):
    """Response from GET /admin/backups/{filename}/assets/{kind}/{id}."""

    filename: str
    asset_kind: str
    asset_id: uuid.UUID
    found: bool
    table_name: str


class AssetRestoreResponse(BaseModel):
    """Response from POST /admin/backups/{filename}/assets/{kind}/{id}/restore."""

    filename: str
    asset_kind: str
    asset_id: uuid.UUID
    restored: bool


def _kind_to_model(asset_kind: str):  # type: ignore[return]
    """Resolve asset kind string to its SQLAlchemy model class.

    Raises HTTPException 422 for unknown kinds.
    """
    from backend.modules.assets.registry import model_for

    try:
        return model_for(asset_kind)
    except (ValueError, KeyError):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Unknown asset kind: {asset_kind!r}",
        )


@router.get(
    "/{filename}/assets/{asset_kind}/{asset_id}",
    response_model=AssetLookupResponse,
)
async def lookup_asset_in_backup(
    filename: str,
    asset_kind: str,
    asset_id: uuid.UUID,
    _admin: AuthUser = Depends(require_system_admin),
) -> AssetLookupResponse:
    """Check whether a specific asset exists in a backup file.

    Runs ``pg_restore --data-only -t <table>`` against the backup (read-only,
    no DB connection) and scans the COPY block for the given asset id.

    Use this to confirm an asset is recoverable before calling the restore
    endpoint, or to compare field values between the backup and live data.
    """
    model_class = _kind_to_model(asset_kind)
    table_name = model_class.__tablename__

    loop = asyncio.get_running_loop()
    try:
        result = await loop.run_in_executor(
            None,
            backup_ops.extract_asset_from_backup,
            filename,
            table_name,
            asset_id,
            model_class,
        )
    except (ValueError, FileNotFoundError) as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc

    return AssetLookupResponse(
        filename=filename,
        asset_kind=asset_kind,
        asset_id=asset_id,
        found=result.found,
        table_name=table_name,
    )


@router.post(
    "/{filename}/assets/{asset_kind}/{asset_id}/restore",
    response_model=AssetRestoreResponse,
    status_code=status.HTTP_200_OK,
)
async def restore_asset_from_backup(
    filename: str,
    asset_kind: str,
    asset_id: uuid.UUID,
    request: Request,
    _admin: AuthUser = Depends(require_system_admin),
) -> AssetRestoreResponse:
    """Restore a single asset row from a backup without a full database restore.

    Extracts the asset's row from the backup (via pg_restore --data-only,
    read-only, no downtime) and upserts it into the live database using
    INSERT ... ON CONFLICT (id) DO UPDATE. The API stays running throughout.

    Emits a ``backup.asset.restore`` audit event.

    Returns ``restored=false`` (not 404) when the asset is not found in the
    backup so the caller can distinguish "backup doesn't contain this asset"
    from authentication / file-not-found errors.
    """
    model_class = _kind_to_model(asset_kind)
    table_name = model_class.__tablename__

    loop = asyncio.get_running_loop()
    try:
        extract = await loop.run_in_executor(
            None,
            backup_ops.extract_asset_from_backup,
            filename,
            table_name,
            asset_id,
            model_class,
        )
    except (ValueError, FileNotFoundError) as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc

    if not extract.found or extract.row_data is None:
        with get_session() as session:
            record_event(
                session=session,
                event_type="backup.asset.restore",
                outcome="failure",
                actor=_admin,
                target_type=asset_kind,
                target_id=str(asset_id),
                ip_address=request.client.host if request.client else None,
                user_agent=request.headers.get("user-agent"),
                details={"backup": filename, "reason": "asset not found in backup"},
            )
        return AssetRestoreResponse(
            filename=filename,
            asset_kind=asset_kind,
            asset_id=asset_id,
            restored=False,
        )

    # Tenant boundary check: the row in the backup must belong to the
    # same tenant as the caller. Allows sysadmins (tenant_id=None) to
    # restore any row; tenant-scoped admins can only restore rows from
    # their own tenant. This closes a cross-tenant data confusion
    # vector if an admin has access to a backup containing data from
    # multiple tenants.
    caller_tenant = get_tenant_id()
    row_tenant = extract.row_data.get("tenant_id")
    if caller_tenant is not None and row_tenant is not None and caller_tenant != row_tenant:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Asset belongs to a different tenant in the backup.",
        )

    with get_session() as session:
        backup_ops.restore_asset_row(session, model_class, extract.row_data)
        record_event(
            session=session,
            event_type="backup.asset.restore",
            outcome="success",
            actor=_admin,
            target_type=asset_kind,
            target_id=str(asset_id),
            ip_address=request.client.host if request.client else None,
            user_agent=request.headers.get("user-agent"),
            details={"backup": filename},
        )
        session.commit()

    return AssetRestoreResponse(
        filename=filename,
        asset_kind=asset_kind,
        asset_id=asset_id,
        restored=True,
    )


__all__ = ["router"]
