"""Per-tenant branding endpoints (enterprise-branding).

Routes:
  GET  /api/admin/tenant/branding       — full BrandingSettings (admin-only)
  PUT  /api/admin/tenant/branding       — replace branding overrides
  POST /api/admin/tenant/branding/logo  — upload logo to object storage
  GET  /api/branding                    — public PublicBrandingRead (by Host or ?slug=)
  GET  /api/branding/logo/{tenant_id}   — serve uploaded logo (public, cached)

Logo URL design: the upload endpoint stores logo_content_type in branding
settings but NOT logo_url (which is reserved for external CDN URLs set via
PUT). public_branding_from_tenant computes /api/branding/logo/{id} dynamically
when logo_content_type is set. This avoids a validator conflict where the
internal path would fail the http(s) SSRF guard on the logo_url field.
"""

from __future__ import annotations

import logging
import uuid
from typing import Optional

from fastapi import (
    APIRouter,
    Depends,
    File,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
    status,
)
from pydantic import BaseModel

from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import get_session, require_tenant_context
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import tenant_scope
from backend.enterprise.tenants.domain_landings import resolve_landings
from backend.enterprise.tenants.domains import host_to_domain
from backend.enterprise.tenants.request_host import request_host, resolve_request_host_tenant
from backend.models.tenants.tenants import Tenant
from backend.modules.object_storage import get_object_storage
from backend.modules.object_storage.base import ObjectNotFoundError
from backend.modules.public_apps.service import publication_link_token
from backend.modules.public_apps.subdomains import resolve_subdomain_publication
from backend.modules.tenants.branding import (
    BrandingSettings,
    PublicBrandingRead,
    PublicLandingRead,
    get_branding,
    get_public_branding,
    public_branding_from_tenant,
    set_branding,
)

logger = logging.getLogger(__name__)

_ALLOWED_LOGO_TYPES = frozenset(
    {
        "image/png",
        "image/jpeg",
        "image/webp",
        "image/svg+xml",
        "image/gif",
    }
)
_MAX_LOGO_BYTES = 5 * 1024 * 1024  # 5 MB


class LogoUploadResponse(BaseModel):
    url: str
    content_type: str
    size_bytes: int


admin_router = APIRouter(prefix="/admin/tenant/branding", tags=["admin", "branding"])
public_router = APIRouter(prefix="/branding", tags=["branding"])


@admin_router.get("", response_model=BrandingSettings)
def get_admin_branding(
    _user: AuthUser = Depends(require_tenant_capability("tenant.settings.read")),
    tenant_id: uuid.UUID = Depends(require_tenant_context),
) -> BrandingSettings:
    with get_session() as session:
        try:
            return get_branding(session, tenant_id=tenant_id)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc


@admin_router.put("", response_model=BrandingSettings)
def put_admin_branding(
    body: BrandingSettings,
    _user: AuthUser = Depends(require_tenant_capability("tenant.settings.write")),
    tenant_id: uuid.UUID = Depends(require_tenant_context),
) -> BrandingSettings:
    """Replace branding overrides. logo_content_type in the body is
    preserved from the current stored value — the upload endpoint owns
    that field and PUT should not clear it."""
    with get_session() as session:
        try:
            # Merge: keep stored logo_content_type so PUT doesn't wipe
            # an uploaded logo when the admin saves other fields.
            current = get_branding(session, tenant_id=tenant_id)
            if body.logo_content_type is None and current.logo_content_type:
                body = body.model_copy(update={"logo_content_type": current.logo_content_type})
            set_branding(session, tenant_id=tenant_id, branding=body)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        session.commit()
        return body


@admin_router.post("/logo", response_model=LogoUploadResponse)
def upload_logo(
    file: UploadFile = File(...),
    _user: AuthUser = Depends(require_tenant_capability("tenant.settings.write")),
    tenant_id: uuid.UUID = Depends(require_tenant_context),
) -> LogoUploadResponse:
    """Upload a logo image (PNG/JPEG/WebP/SVG/GIF, max 5 MB).

    Stores the file in object storage at tenant-logos/{tenant_id}.
    Sets logo_content_type on the branding settings; logo_url is left
    unchanged so external CDN URLs are not overwritten. The public serve
    URL /api/branding/logo/{tenant_id} is computed dynamically from
    logo_content_type — it is not stored on branding.
    """
    content_type = file.content_type or ""
    if content_type not in _ALLOWED_LOGO_TYPES:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail=f"Unsupported type {content_type!r}. Allowed: {sorted(_ALLOWED_LOGO_TYPES)}",
        )

    # Sync route: the storage write and DB update below block, so the whole
    # handler runs in the threadpool rather than on the event loop.
    data = file.file.read()
    if len(data) > _MAX_LOGO_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"File exceeds 5 MB limit ({len(data)} bytes)",
        )

    # Store-first: if the DB write fails, the object is orphaned at the
    # same key (overwrite). The serve endpoint returns 404 or the prior
    # logo until a re-upload restores consistency. Store-first is safer
    # than DB-first because it avoids a window where branding points at
    # a key that does not exist yet.
    key = f"tenant-logos/{tenant_id}"
    get_object_storage().put(key, data, content_type=content_type)

    with get_session() as session:
        try:
            current = get_branding(session, tenant_id=tenant_id)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        # model_copy bypasses field validators so we can set logo_content_type
        # without triggering unrelated validators on the existing fields.
        updated = current.model_copy(update={"logo_content_type": content_type})
        try:
            set_branding(session, tenant_id=tenant_id, branding=updated)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        session.commit()

    return LogoUploadResponse(
        url=f"/api/branding/logo/{tenant_id}",
        content_type=content_type,
        size_bytes=len(data),
    )


@admin_router.delete("/logo", status_code=status.HTTP_204_NO_CONTENT, response_class=Response)
def delete_logo(
    _user: AuthUser = Depends(require_tenant_capability("tenant.settings.write")),
    tenant_id: uuid.UUID = Depends(require_tenant_context),
) -> Response:
    """Remove the uploaded logo. Clears logo_content_type from branding
    so the serve endpoint returns 404. Does not delete the object storage
    entry (it will be overwritten on the next upload)."""
    with get_session() as session:
        try:
            current = get_branding(session, tenant_id=tenant_id)
            updated = current.model_copy(update={"logo_content_type": None})
            set_branding(session, tenant_id=tenant_id, branding=updated)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@public_router.get("", response_model=PublicBrandingRead)
def get_public_branding_endpoint(
    request: Request,
    slug: Optional[str] = Query(default=None, min_length=1, max_length=64),
) -> PublicBrandingRead:
    # Sync: the host, tenant and landing reads block, so the route runs in the
    # threadpool rather than on the event loop.
    host_tenant = resolve_request_host_tenant(request)
    result: Optional[PublicBrandingRead] = None
    # An anonymous request has no ambient tenant; the lookups below read the
    # host's tenant's rows explicitly.
    with tenant_scope(None), get_session() as session:
        tenant = session.get(Tenant, host_tenant.tenant_id) if host_tenant else None
        if tenant is not None and host_tenant is not None:
            landings = [
                PublicLandingRead(
                    path=landing.path,
                    opens=landing.opens,  # type: ignore[arg-type]
                    link=landing.link,
                )
                for landing in resolve_landings(session, domain_id=host_tenant.domain_id)
            ]
            if not landings:
                sub_pub = resolve_subdomain_publication(session, domain=host_tenant.domain)
                if sub_pub is not None:
                    token = publication_link_token(sub_pub)
                    if token:
                        landings = [PublicLandingRead(path="/", opens="app", link=token)]
            result = public_branding_from_tenant(tenant).model_copy(
                update={
                    "custom_domain": host_tenant.domain,
                    "organization_slug": tenant.slug,
                    "landings": landings,
                }
            )
        else:
            host_domain = host_to_domain(request_host(request))
            sub_pub = (
                resolve_subdomain_publication(session, domain=host_domain)
                if host_domain is not None
                else None
            )
            if sub_pub is not None:
                token = publication_link_token(sub_pub)
                if token:
                    result = PublicBrandingRead(
                        display_name=sub_pub.display_name,
                        logo_url=None,
                        primary_color=None,
                        accent_color=None,
                        background_color=None,
                        foreground_color=None,
                        card_color=None,
                        muted_color=None,
                        border_color=None,
                        destructive_color=None,
                        support_email=None,
                        default_locale=None,
                        default_theme=None,
                        custom_domain=host_domain,
                        organization_slug=None,
                        landings=[PublicLandingRead(path="/", opens="app", link=token)],
                    )
            if result is None and slug is not None:
                result = get_public_branding(session, slug=slug)
    if result is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="tenant not found")
    return result


@public_router.get("/logo/{tenant_id}")
def serve_logo(tenant_id: uuid.UUID) -> Response:
    """Stream the tenant's uploaded logo. Public, unauthenticated.
    Cache-Control: public, max-age=3600 so login pages don't hit the
    API on every load.

    Sync so the storage read runs in the threadpool, not on the event loop.
    The read enters the logo tenant's storage scope: the upload stored it
    under that tenant, and an anonymous request carries no ambient tenant, so
    tenant-scoped storage would otherwise refuse it as unscoped."""
    with get_session() as session:
        try:
            branding = get_branding(session, tenant_id=tenant_id)
        except LookupError:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="tenant not found")

    if not branding.logo_content_type:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="no logo uploaded")

    key = f"tenant-logos/{tenant_id}"
    try:
        with tenant_scope(tenant_id):
            data = get_object_storage().get(key)
    except ObjectNotFoundError:
        logger.warning("tenant %s has logo_content_type but no object at key %r", tenant_id, key)
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="logo not found")

    return Response(
        content=data,
        media_type=branding.logo_content_type,
        headers={"Cache-Control": "public, max-age=3600", "Content-Length": str(len(data))},
    )


__all__ = ["admin_router", "public_router"]
