"""Admin routes for issuing, listing, and revoking share links."""

from __future__ import annotations

import uuid
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlmodel import select

from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import get_session, parse_actor, require_tenant_context
from backend.api.share_links.schemas import (
    ShareLinkIssueRequest,
    ShareLinkIssueResponse,
    ShareLinkListEntry,
)
from backend.core.auth.base import AuthUser
from backend.core.ops.audit_log import record_event
from backend.models.assets.share_links import AssetShareLink
from backend.modules.share_links import (
    SHAREABLE_KINDS,
    InvalidShareLinkError,
    issue_share_link,
    list_share_links,
    revoke_share_link,
)

admin_router = APIRouter(prefix="/share-links", tags=["share-links"])


@admin_router.post(
    "",
    response_model=ShareLinkIssueResponse,
    status_code=status.HTTP_201_CREATED,
)
def issue_share(
    body: ShareLinkIssueRequest,
    user: AuthUser = Depends(
        require_tenant_capability("tenant.integration.manage", read_tenant_records=True)
    ),
    tenant_id: uuid.UUID = Depends(require_tenant_context),
) -> ShareLinkIssueResponse:
    """Issue a new share link. Plaintext is shown once."""
    if body.asset_kind not in SHAREABLE_KINDS:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=(
                f"asset_kind {body.asset_kind!r} is not shareable; "
                f"allowed: {sorted(SHAREABLE_KINDS)}"
            ),
        )
    actor_id = parse_actor(user)
    with get_session() as session:
        try:
            issued = issue_share_link(
                session,
                asset_kind=body.asset_kind,
                asset_id=body.asset_id,
                password=body.password,
                expires_at=body.expires_at,
                max_views=body.max_views,
                created_by=actor_id,
                tenant_id=tenant_id,
            )
        except InvalidShareLinkError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(exc),
            ) from exc
        session.commit()
        record_event(
            session=session,
            event_type="share.link.issued",
            actor=user,
            target_type=issued.asset_kind,
            target_id=str(issued.asset_id),
            details={
                "share_link_id": str(issued.id),
                "has_password": issued.has_password,
                "expires_at": (issued.expires_at.isoformat() if issued.expires_at else None),
                "max_views": issued.max_views,
            },
        )
        session.commit()
        return ShareLinkIssueResponse(
            id=issued.id,
            plaintext=issued.plaintext,
            asset_kind=issued.asset_kind,
            asset_id=issued.asset_id,
            has_password=issued.has_password,
            expires_at=issued.expires_at,
            max_views=issued.max_views,
            created_at=issued.created_at,
        )


@admin_router.get("", response_model=list[ShareLinkListEntry])
def list_shares(
    asset_kind: Optional[str] = Query(default=None, max_length=64),
    asset_id: Optional[uuid.UUID] = Query(default=None),
    include_revoked: bool = Query(default=False),
    include_expired: bool = Query(default=False),
    _user: AuthUser = Depends(require_tenant_capability("tenant.integration.manage")),
    tenant_id: uuid.UUID = Depends(require_tenant_context),
) -> list[ShareLinkListEntry]:
    """List share links for the caller's tenant."""
    if asset_kind is not None and asset_kind not in SHAREABLE_KINDS:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=(
                f"asset_kind {asset_kind!r} is not shareable; allowed: {sorted(SHAREABLE_KINDS)}"
            ),
        )
    with get_session() as session:
        rows = list_share_links(
            session,
            tenant_id=tenant_id,
            asset_kind=asset_kind,
            asset_id=asset_id,
            include_revoked=include_revoked,
            include_expired=include_expired,
        )
    return [
        ShareLinkListEntry(
            id=row.id,
            asset_kind=row.asset_kind,
            asset_id=row.asset_id,
            has_password=row.password_hash is not None,
            expires_at=row.expires_at,
            max_views=row.max_views,
            view_count=row.view_count,
            revoked_at=row.revoked_at,
            created_at=row.created_at,
            created_by=row.created_by,
        )
        for row in rows
    ]


@admin_router.delete(
    "/{link_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
)
def revoke_share(
    link_id: uuid.UUID,
    user: AuthUser = Depends(require_tenant_capability("tenant.integration.manage")),
    tenant_id: uuid.UUID = Depends(require_tenant_context),
) -> Response:
    with get_session() as session:
        link = session.scalars(
            select(AssetShareLink)
            .where(AssetShareLink.id == link_id)
            .where(AssetShareLink.tenant_id == tenant_id)
        ).first()
        ok = revoke_share_link(session, link_id=link_id, tenant_id=tenant_id)
        if not ok:
            raise HTTPException(status_code=404, detail="share link not found")
        session.commit()
        if link is not None:
            record_event(
                session=session,
                event_type="share.link.revoked",
                actor=user,
                target_type=link.asset_kind,
                target_id=str(link.asset_id),
                details={
                    "share_link_id": str(link.id),
                    "view_count_at_revoke": link.view_count,
                },
            )
            session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


__all__ = ["admin_router", "issue_share", "list_shares", "revoke_share"]
