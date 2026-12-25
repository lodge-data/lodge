"""Tenant admin route domain."""

from __future__ import annotations

import logging
import uuid
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlmodel import SQLModel

from backend.api.auth import require_system_admin
from backend.api.deps import get_session
from backend.core.auth.base import AuthUser
from backend.enterprise.api.admin_tenants.common import _actor_or_none
from backend.enterprise.entitlements import require_enterprise_admin_entitlement
from backend.modules.tenants.service import (
    get_tenant_by_id,
)
from backend.modules.tenants.shares import (
    InvalidShareError,
    ShareSummary,
    TenantShareError,
    grant_share,
    list_shares_granted_by,
    list_shares_received_by,
    revoke_share,
)

logger = logging.getLogger(__name__)

# Enterprise-plan gate: every route in this router 403s on a
# Business deployment (see backend.enterprise.entitlements).
router = APIRouter(dependencies=[Depends(require_enterprise_admin_entitlement)])


class _ShareRead(SQLModel):
    """Public projection of a TenantShareAgreement."""

    id: uuid.UUID
    tenant_owner_id: uuid.UUID
    tenant_recipient_id: uuid.UUID
    asset_kind: str
    asset_id: uuid.UUID
    granted_by_user_id: Optional[uuid.UUID]
    granted_at: datetime
    revoked_at: Optional[datetime]
    revoked_by_user_id: Optional[uuid.UUID]


def _share_to_read(s: ShareSummary) -> _ShareRead:
    return _ShareRead(
        id=s.id,
        tenant_owner_id=s.tenant_owner_id,
        tenant_recipient_id=s.tenant_recipient_id,
        asset_kind=s.asset_kind,
        asset_id=s.asset_id,
        granted_by_user_id=s.granted_by_user_id,
        granted_at=s.granted_at,
        revoked_at=s.revoked_at,
        revoked_by_user_id=s.revoked_by_user_id,
    )


@router.post(
    "/{owner_tenant_id}/shares/{recipient_tenant_id}/{asset_kind}/{asset_id}",
    response_model=_ShareRead,
    status_code=status.HTTP_201_CREATED,
)
def grant_tenant_share_endpoint(
    owner_tenant_id: uuid.UUID,
    recipient_tenant_id: uuid.UUID,
    asset_kind: str,
    asset_id: uuid.UUID,
    _admin: AuthUser = Depends(require_system_admin),
) -> _ShareRead:
    """Grant the recipient tenant read access to one asset.

    Idempotent on an active grant (returns the existing row).
    Re-activates a soft-revoked grant when one exists. The
    self-share guard rejects attempts where owner == recipient.

    Both tenants must exist; missing tenants surface as 404 from
    the FK violation in the service layer (mapped to 500 here
    since FK violations indicate a stale-data race).
    """
    actor_id = _actor_or_none(_admin)
    with get_session() as session:
        # Pre-validate both tenants exist (anti-enumeration: same
        # 404 whether the owner or recipient is missing). This
        # also catches the soft-deleted case — deleted tenants
        # can't grant or receive new shares.
        owner = get_tenant_by_id(session, owner_tenant_id)
        recipient = get_tenant_by_id(session, recipient_tenant_id)
        if owner is None or recipient is None:
            raise HTTPException(status_code=404, detail="Tenant not found")
        try:
            summary = grant_share(
                session,
                owner_tenant_id=owner_tenant_id,
                recipient_tenant_id=recipient_tenant_id,
                asset_kind=asset_kind,
                asset_id=asset_id,
                actor_id=actor_id,
            )
        except InvalidShareError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=str(exc),
            ) from exc
        except TenantShareError as exc:
            logger.exception(
                "grant_share unexpected failure for owner=%s recipient=%s kind=%s id=%s",
                owner_tenant_id,
                recipient_tenant_id,
                asset_kind,
                asset_id,
            )
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Share grant failed. Check server logs.",
            ) from exc
        session.commit()
        return _share_to_read(summary)


@router.delete(
    "/{owner_tenant_id}/shares/{recipient_tenant_id}/{asset_kind}/{asset_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def revoke_tenant_share_endpoint(
    owner_tenant_id: uuid.UUID,
    recipient_tenant_id: uuid.UUID,
    asset_kind: str,
    asset_id: uuid.UUID,
    _admin: AuthUser = Depends(require_system_admin),
) -> None:
    """Revoke a live grant. Idempotent — 204 whether or not a
    live grant existed (matches the secrets-delete pattern: no
    presence oracle on the (owner, recipient, asset) tuple)."""
    actor_id = _actor_or_none(_admin)
    with get_session() as session:
        try:
            revoke_share(
                session,
                owner_tenant_id=owner_tenant_id,
                recipient_tenant_id=recipient_tenant_id,
                asset_kind=asset_kind,
                asset_id=asset_id,
                actor_id=actor_id,
            )
        except InvalidShareError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=str(exc),
            ) from exc
        session.commit()


@router.get(
    "/{tenant_id}/shares",
    response_model=list[_ShareRead],
)
def list_tenant_shares_endpoint(
    tenant_id: uuid.UUID,
    direction: str = Query(default="granted"),
    include_revoked: bool = Query(default=False),
    _admin: AuthUser = Depends(require_system_admin),
) -> list[_ShareRead]:
    """List shares either granted by or received by this tenant.

    ``direction=granted`` (default) → shares this tenant has
    given out.  ``direction=received`` → shares this tenant has
    been granted by others.  ``include_revoked=true`` surfaces
    soft-revoked rows for audit views.
    """
    if direction not in ("granted", "received"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="direction must be 'granted' or 'received'",
        )
    with get_session() as session:
        tenant = get_tenant_by_id(session, tenant_id, include_deleted=True)
        if tenant is None:
            raise HTTPException(status_code=404, detail="Tenant not found")
        if direction == "granted":
            rows = list_shares_granted_by(
                session,
                tenant_id=tenant_id,
                include_revoked=include_revoked,
            )
        else:
            rows = list_shares_received_by(
                session,
                tenant_id=tenant_id,
                include_revoked=include_revoked,
            )
        return [_share_to_read(r) for r in rows]
