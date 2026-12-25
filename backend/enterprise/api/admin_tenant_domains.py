"""Per-tenant custom-domain management endpoints.

Routes — all admin-only, all scoped to the caller's
tenant:

  GET    /api/admin/tenant/domains
         List the tenant's bound hostnames.

  POST   /api/admin/tenant/domains
         Bind a new hostname. 422 on bad shape, 409 on
         collision with another tenant's binding.

  POST   /api/admin/tenant/domains/{domain_id}/verify
         Check the DNS TXT challenge.

  PUT    /api/admin/tenant/domains/{domain_id}/email-links
         Use (or stop using) a verified domain for the tenant's emailed
         links. 409 for an unverified domain.

  DELETE /api/admin/tenant/domains/{domain_id}
         Remove a binding. 404 for unknown / cross-tenant id.

  GET    /api/admin/tenant/domains/landing-apps
         The tenant's apps published for its organization: what a
         domain path may open.

  GET    /api/admin/tenant/domains/{domain_id}/landings
  PUT    /api/admin/tenant/domains/{domain_id}/landings
  DELETE /api/admin/tenant/domains/{domain_id}/landings/{landing_id}
         Which app each path of a verified domain opens.

The actual Host-based resolution lives on the public
``/api/branding`` endpoint (see backend/enterprise/api/admin_branding.py)
— that endpoint stays unauth so login pages can render
branding before the user signs in.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field
from sqlmodel import col, select

from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import get_session, require_tenant_context
from backend.core.auth.base import AuthUser
from backend.core.ops.audit_log import record_event
from backend.enterprise.tenants.domain_landings import (
    InvalidLandingError,
    list_landings,
    normalize_landing_path,
    organization_apps,
    remove_landing,
    set_landing,
)
from backend.enterprise.tenants.domains import (
    PROOF_PATH,
    DomainCollisionError,
    DomainNotServedError,
    DomainNotVerifiedError,
    InvalidDomainError,
    add_domain,
    challenge_record_name,
    check_domain_challenge,
    domain_proof,
    list_domains,
    prove_domain_serves_lodge,
    remove_domain,
    routing_target,
    set_link_domain,
    valid_proof_nonce,
)
from backend.enterprise.tenants.request_host import resolve_request_host_tenant
from backend.models.tenants.custom_domain_landings import TenantDomainLanding
from backend.models.tenants.custom_domains import TenantCustomDomain
from backend.models.workspaces.app import AppWorkspace

logger = logging.getLogger(__name__)


admin_router = APIRouter(
    prefix="/admin/tenant/domains",
    tags=["admin", "branding", "domains"],
)
proof_router = APIRouter(prefix=PROOF_PATH.removeprefix("/api").rstrip("/"), tags=["domains"])


class TenantCustomDomainRead(BaseModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    tenant_id: uuid.UUID
    domain: str
    verification_status: str
    verification_token: str
    verification_record_name: str = ""
    # Where the tenant points the domain's CNAME (None when the deployment
    # has no public origin configured).
    routing_target: str | None = None
    verified_at: datetime | None
    last_checked_at: datetime | None
    last_error: str | None
    use_for_links: bool
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_row(cls, row: object) -> "TenantCustomDomainRead":
        model = cls.model_validate(row)
        model.verification_record_name = challenge_record_name(model.domain)
        model.routing_target = routing_target()
        return model


class TenantCustomDomainCreate(BaseModel):
    domain: str = Field(min_length=1, max_length=253)


class TenantCustomDomainEmailLinks(BaseModel):
    enabled: bool


@admin_router.get("", response_model=list[TenantCustomDomainRead])
def list_tenant_domains(
    _user: AuthUser = Depends(require_tenant_capability("tenant.settings.read")),
    tenant_id: uuid.UUID = Depends(require_tenant_context),
) -> list[TenantCustomDomainRead]:
    with get_session() as session:
        rows = list_domains(session, tenant_id=tenant_id)
        return [TenantCustomDomainRead.from_row(r) for r in rows]


@admin_router.post(
    "",
    response_model=TenantCustomDomainRead,
    status_code=status.HTTP_201_CREATED,
)
def create_tenant_domain(
    body: TenantCustomDomainCreate,
    _user: AuthUser = Depends(require_tenant_capability("tenant.settings.write")),
    tenant_id: uuid.UUID = Depends(require_tenant_context),
) -> TenantCustomDomainRead:
    with get_session() as session:
        try:
            row = add_domain(session, tenant_id=tenant_id, domain=body.domain)
        except InvalidDomainError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(exc),
            ) from exc
        except DomainCollisionError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        session.commit()
        # Return a freshly-validated read model so the response
        # carries the canonicalized + DB-populated timestamps.
        return TenantCustomDomainRead.from_row(row)


@admin_router.post("/{domain_id}/verify", response_model=TenantCustomDomainRead)
def verify_tenant_domain(
    domain_id: uuid.UUID,
    _user: AuthUser = Depends(require_tenant_capability("tenant.settings.write")),
    tenant_id: uuid.UUID = Depends(require_tenant_context),
) -> TenantCustomDomainRead:
    with get_session() as session:
        try:
            row = check_domain_challenge(session, tenant_id=tenant_id, domain_id=domain_id)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail="domain not found") from exc
        session.commit()
        return TenantCustomDomainRead.from_row(row)


@admin_router.put("/{domain_id}/email-links", response_model=TenantCustomDomainRead)
async def set_tenant_domain_email_links(
    domain_id: uuid.UUID,
    body: TenantCustomDomainEmailLinks,
    # Emailed links carry password-setup and sign-in secrets: deciding where
    # they go is user management, not a display setting.
    _user: AuthUser = Depends(require_tenant_capability("tenant.user.manage")),
    tenant_id: uuid.UUID = Depends(require_tenant_context),
) -> TenantCustomDomainRead:
    if body.enabled:
        with get_session() as session:
            row = session.get(TenantCustomDomain, domain_id)
            domain = row.domain if row is not None and row.tenant_id == tenant_id else None
        if domain is None:
            raise HTTPException(status_code=404, detail="domain not found")
        try:
            await prove_domain_serves_lodge(domain)
        except DomainNotServedError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    with get_session() as session:
        try:
            row = set_link_domain(
                session, tenant_id=tenant_id, domain_id=domain_id, enabled=body.enabled
            )
        except LookupError as exc:
            raise HTTPException(status_code=404, detail="domain not found") from exc
        except DomainNotVerifiedError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
        session.commit()
        return TenantCustomDomainRead.from_row(row)


class LandingAppRead(BaseModel):
    app_workspace_id: uuid.UUID
    name: str
    project_id: uuid.UUID
    project_name: str


class DomainLandingRead(BaseModel):
    id: uuid.UUID
    path: str
    #: ``app`` or ``apps_page`` (the organization's Apps page).
    opens: Literal["app", "apps_page"]
    #: The app it opens; ``None`` for the Apps page.
    app_workspace_id: uuid.UUID | None
    app_name: str | None
    #: Whether visiting the path opens something right now: false once its
    #: app is revoked, archived or no longer published for the organization.
    live: bool


class DomainLandingWrite(BaseModel):
    model_config = {"extra": "forbid"}

    path: str = Field(min_length=1, max_length=80)
    #: ``app`` (with ``app_workspace_id``) or ``apps_page`` (without).
    opens: Literal["app", "apps_page"] = "app"
    app_workspace_id: uuid.UUID | None = None


@admin_router.get("/landing-apps", response_model=list[LandingAppRead])
def list_landing_apps(
    _user: AuthUser = Depends(require_tenant_capability("tenant.settings.read")),
    tenant_id: uuid.UUID = Depends(require_tenant_context),
) -> list[LandingAppRead]:
    with get_session() as session:
        return [
            LandingAppRead.model_validate(app, from_attributes=True)
            for app in organization_apps(session, tenant_id=tenant_id)
        ]


def _landing_reads(
    session, *, tenant_id: uuid.UUID, domain_id: uuid.UUID
) -> list[DomainLandingRead]:
    states = list_landings(session, tenant_id=tenant_id, domain_id=domain_id)
    names = dict(
        session.exec(
            select(AppWorkspace.id, AppWorkspace.name).where(
                col(AppWorkspace.id).in_(
                    [state.row.app_workspace_id for state in states if state.row.app_workspace_id]
                )
            )
        ).all()
    )
    return [
        DomainLandingRead(
            id=state.row.id,
            path=state.row.path,
            opens=state.row.opens,  # type: ignore[arg-type]
            app_workspace_id=state.row.app_workspace_id,
            app_name=names.get(state.row.app_workspace_id) if state.row.app_workspace_id else None,
            live=state.live,
        )
        for state in states
    ]


@admin_router.get("/{domain_id}/landings", response_model=list[DomainLandingRead])
def list_domain_landings(
    domain_id: uuid.UUID,
    _user: AuthUser = Depends(require_tenant_capability("tenant.settings.read")),
    tenant_id: uuid.UUID = Depends(require_tenant_context),
) -> list[DomainLandingRead]:
    with get_session() as session:
        try:
            return _landing_reads(session, tenant_id=tenant_id, domain_id=domain_id)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail="domain not found") from exc


@admin_router.put("/{domain_id}/landings", response_model=list[DomainLandingRead])
def set_domain_landing(
    domain_id: uuid.UUID,
    body: DomainLandingWrite,
    request: Request,
    _user: AuthUser = Depends(require_tenant_capability("tenant.settings.write")),
    tenant_id: uuid.UUID = Depends(require_tenant_context),
) -> list[DomainLandingRead]:
    with get_session() as session:
        try:
            path = normalize_landing_path(body.path)
            previous_row = session.exec(
                select(TenantDomainLanding)
                .where(
                    col(TenantDomainLanding.tenant_id) == tenant_id,
                    col(TenantDomainLanding.domain_id) == domain_id,
                    col(TenantDomainLanding.path) == path,
                )
                .with_for_update()
            ).first()
            previous = previous_row.app_workspace_id if previous_row else None
            previous_opens = previous_row.opens if previous_row else None
            row = set_landing(
                session,
                tenant_id=tenant_id,
                domain_id=domain_id,
                path=body.path,
                app_workspace_id=body.app_workspace_id,
                opens=body.opens,
            )
        except InvalidLandingError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
            ) from exc
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        record_event(
            session=session,
            event_type="app_domain_landing.set",
            actor=_user,
            target_type="tenant_domain_landing",
            target_id=str(row.id),
            ip_address=request.client.host if request.client else None,
            user_agent=request.headers.get("user-agent"),
            details={
                **({"api_key_id": str(_user.api_key_id)} if _user.api_key_id else {}),
                "domain_id": str(domain_id),
                "path": row.path,
                "opens": row.opens,
                "app_workspace_id": str(row.app_workspace_id) if row.app_workspace_id else None,
                "previous_opens": previous_opens,
                "previous_app_workspace_id": str(previous) if previous else None,
            },
            required=True,
        )
        session.commit()
        return _landing_reads(session, tenant_id=tenant_id, domain_id=domain_id)


@admin_router.delete(
    "/{domain_id}/landings/{landing_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
)
def delete_domain_landing(
    domain_id: uuid.UUID,
    landing_id: uuid.UUID,
    request: Request,
    _user: AuthUser = Depends(require_tenant_capability("tenant.settings.write")),
    tenant_id: uuid.UUID = Depends(require_tenant_context),
) -> Response:
    with get_session() as session:
        row = session.get(TenantDomainLanding, landing_id, with_for_update=True)
        if not remove_landing(
            session, tenant_id=tenant_id, domain_id=domain_id, landing_id=landing_id
        ):
            raise HTTPException(status_code=404, detail="landing not found")
        assert row is not None
        record_event(
            session=session,
            event_type="app_domain_landing.removed",
            actor=_user,
            target_type="tenant_domain_landing",
            target_id=str(landing_id),
            ip_address=request.client.host if request.client else None,
            user_agent=request.headers.get("user-agent"),
            details={
                **({"api_key_id": str(_user.api_key_id)} if _user.api_key_id else {}),
                "domain_id": str(domain_id),
                "path": row.path,
                "opens": row.opens,
                "app_workspace_id": str(row.app_workspace_id) if row.app_workspace_id else None,
            },
            required=True,
        )
        session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@proof_router.get("/{nonce}", include_in_schema=False)
def custom_domain_proof(nonce: str, request: Request) -> dict[str, str]:
    """Answer the email-link check: proves this verified domain reaches this deployment.

    Public by necessity (the deployment fetches it over the domain). It
    answers only on a verified tenant domain, only for a well-formed nonce,
    and reveals nothing but an HMAC of the two.
    """
    host_tenant = resolve_request_host_tenant(request)
    if host_tenant is None or not valid_proof_nonce(nonce):
        raise HTTPException(status_code=404, detail="Not found")
    return {"proof": domain_proof(host_tenant.domain, nonce)}


@admin_router.delete(
    "/{domain_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
)
def delete_tenant_domain(
    domain_id: uuid.UUID,
    _user: AuthUser = Depends(require_tenant_capability("tenant.settings.write")),
    tenant_id: uuid.UUID = Depends(require_tenant_context),
) -> Response:
    with get_session() as session:
        deleted = remove_domain(session, tenant_id=tenant_id, domain_id=domain_id)
        if not deleted:
            # Anti-enumeration: same 404 for missing-row and
            # cross-tenant probe.
            raise HTTPException(status_code=404, detail="domain not found")
        session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


__all__ = ["admin_router", "proof_router"]
