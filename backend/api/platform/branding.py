from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlmodel import col, select

from backend.api.auth.dependencies import get_current_user
from backend.api.deps import get_session
from backend.core.auth.base import AuthUser
from backend.models.tenants.tenants import Tenant
from backend.modules.tenants.branding import PublicBrandingRead, public_branding_from_tenant

router = APIRouter(prefix="/branding", tags=["branding"])
PUBLIC_BRANDING_CACHE_CONTROL = "public, max-age=600, stale-while-revalidate=86400"
CURRENT_BRANDING_CACHE_CONTROL = "private, max-age=600, stale-while-revalidate=86400"


@router.get("", response_model=PublicBrandingRead | None)
def read_public_branding(
    response: Response,
) -> PublicBrandingRead | None:
    """Return public branding only when it is unambiguous.

    The frontend calls this endpoint without credentials on every app load.
    Until custom-domain tenant resolution exists, returning branding from an
    arbitrary active tenant would leak the wrong organization's brand in
    multi-tenant deployments. A single active tenant is safe and keeps
    single-tenant deployments branded; zero or many active tenants fall back to
    neutral Lodge UI via ``null``.
    """

    response.headers["Cache-Control"] = PUBLIC_BRANDING_CACHE_CONTROL
    with get_session() as session:
        tenants = session.exec(
            select(Tenant)
            .where(col(Tenant.deleted_at).is_(None))
            .where(col(Tenant.status) == "active")
            .order_by(col(Tenant.created_at))
            .limit(2)
        ).all()
    if len(tenants) != 1:
        return None
    return public_branding_from_tenant(tenants[0])


@router.get("/current", response_model=PublicBrandingRead)
def read_current_user_branding(
    response: Response,
    user: AuthUser = Depends(get_current_user),
) -> PublicBrandingRead:
    response.headers["Cache-Control"] = CURRENT_BRANDING_CACHE_CONTROL
    if user.tenant_id is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="tenant not found")

    with get_session() as session:
        tenant = session.exec(select(Tenant).where(col(Tenant.id) == user.tenant_id)).first()
    if tenant is None or tenant.deleted_at is not None or tenant.status != "active":
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="tenant not found")
    return public_branding_from_tenant(tenant)
