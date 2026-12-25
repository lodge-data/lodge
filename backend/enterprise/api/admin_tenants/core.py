"""Tenant admin route domain."""

from __future__ import annotations

import logging
import uuid
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.exc import IntegrityError
from sqlmodel import SQLModel

from backend.api.auth import require_system_admin
from backend.api.deps import get_session
from backend.core.auth.base import AuthUser
from backend.enterprise.api.admin_tenants.common import _actor_or_none
from backend.models.tenants.tenants import (
    TenantCreate,
    TenantRead,
    TenantUpdate,
)
from backend.modules.metering.policy import RealtimeServiceNotConfigured
from backend.modules.tenants.limits import TenantLimitExceededError
from backend.modules.tenants.onboarding import TenantOnboardRequest
from backend.modules.tenants.service import (
    DuplicateTenantError,
    IllegalTenantTransitionError,
    InvalidTenantSettingsError,
    TenantNotFoundError,
    create_tenant,
    get_tenant_by_id,
    list_tenants,
    set_tenant_status,
    update_tenant_metadata,
)
from backend.modules.tenants.settings import (
    TenantSettings,
    TenantSettingsError,
    parse_settings,
    update_settings,
)

logger = logging.getLogger(__name__)

router = APIRouter()

_VALID_STATUS_FILTERS = ("active", "suspended", "deleted")


@router.post(
    "",
    response_model=TenantRead,
    status_code=status.HTTP_201_CREATED,
)
def create_tenant_endpoint(
    body: TenantCreate,
    _admin: AuthUser = Depends(require_system_admin),
) -> TenantRead:
    """Provision a new tenant.

    Returns 409 if (name) or (slug) collide with an existing
    non-deleted tenant.
    """
    actor_id = _actor_or_none(_admin)
    with get_session() as session:
        try:
            tenant = create_tenant(
                session,
                name=body.name,
                slug=body.slug,
                display_name=body.display_name,
                settings=body.settings,
                actor_id=actor_id,
            )
        except DuplicateTenantError as exc:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=str(exc),
            ) from exc
        except TenantLimitExceededError as exc:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=str(exc),
            ) from exc
        except RealtimeServiceNotConfigured as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(exc),
            ) from exc
        session.commit()
        session.refresh(tenant)
        return TenantRead.model_validate(tenant)


@router.get("", response_model=list[TenantRead])
def list_tenants_endpoint(
    status_filter: Optional[str] = Query(default=None),
    include_deleted: bool = Query(default=False),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    _admin: AuthUser = Depends(require_system_admin),
) -> list[TenantRead]:
    """Newest-first paginated list. ``status_filter`` narrows
    to one status; ``include_deleted=true`` surfaces tombstones
    (off by default so the list endpoint doesn't double as a
    soft-delete graveyard for casual browsing)."""
    if status_filter is not None and status_filter not in _VALID_STATUS_FILTERS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(f"status_filter must be one of: {', '.join(_VALID_STATUS_FILTERS)}"),
        )
    with get_session() as session:
        rows = list_tenants(
            session,
            status_filter=status_filter,
            include_deleted=include_deleted,
            limit=limit,
            offset=offset,
        )
        return [TenantRead.model_validate(t) for t in rows]


@router.get("/{tenant_id}", response_model=TenantRead)
def read_tenant_endpoint(
    tenant_id: uuid.UUID,
    _admin: AuthUser = Depends(require_system_admin),
) -> TenantRead:
    with get_session() as session:
        tenant = get_tenant_by_id(session, tenant_id)
        if tenant is None:
            # 404 covers both "no such id" and "soft-deleted" —
            # admin who needs to inspect a tombstone uses the
            # list endpoint with include_deleted=true.
            raise HTTPException(status_code=404, detail="Tenant not found")
        return TenantRead.model_validate(tenant)


class _HealthCheckResponse(SQLModel):
    name: str
    status: str
    message: str


class _TenantHealthResponse(SQLModel):
    """Per-tenant post-provisioning health report.

    ``overall`` is the worst-of per-check status: ``fail`` means
    the tenant is broken until the operator fixes it; ``warn`` is
    a functional-but-incomplete state worth investigating; ``ok``
    means provisioning landed cleanly.

    Operators consume this via the admin UI; the per-check
    messages double as remediation pointers (each warning carries
    the API endpoint to call to address it).
    """

    tenant_id: uuid.UUID
    overall: str
    checks: list[_HealthCheckResponse]


@router.get("/{tenant_id}/health", response_model=_TenantHealthResponse)
def tenant_health_endpoint(
    tenant_id: uuid.UUID,
    _admin: AuthUser = Depends(require_system_admin),
) -> _TenantHealthResponse:
    """Run the post-provisioning health checks for a tenant and
    return the aggregate report. Read-only — surfacing a gap does
    NOT auto-fix it; operators decide which remediation runbook
    to follow based on the report's findings.
    """
    from backend.modules.tenants.health import build_tenant_health_report

    with get_session() as session:
        report = build_tenant_health_report(session, tenant_id)
    return _TenantHealthResponse(
        tenant_id=report.tenant_id,
        overall=report.overall,
        checks=[
            _HealthCheckResponse(name=c.name, status=c.status, message=c.message)
            for c in report.checks
        ],
    )


class _OnboardStepResponse(SQLModel):
    name: str
    status: str
    detail: str


class _OnboardResponse(SQLModel):
    """Full report from a one-shot tenant onboarding.

    Each step's status is ``ok`` (succeeded), ``skipped`` (operator
    didn't supply input for it, or a prerequisite earlier step
    failed), or ``failed`` (with the exception detail). The
    embedded health report at ``health`` lets operators verify
    the post-bootstrap state without another request.
    """

    tenant_id: uuid.UUID
    steps: list[_OnboardStepResponse]
    health: _TenantHealthResponse


@router.post(
    "/onboard",
    response_model=_OnboardResponse,
    status_code=status.HTTP_201_CREATED,
)
def onboard_tenant_endpoint(
    body: TenantOnboardRequest,
    user: AuthUser = Depends(require_system_admin),
) -> _OnboardResponse:
    """One-shot SaaS tenant bootstrap.

    Runs the provisioning sequence (tenant + first admin + initial
    project + branding + OIDC) and returns the health report so
    the operator confirms the result. Each step's failure is
    captured per-step; earlier successes are NOT rolled back —
    operators retry from the failed step.
    """
    from backend.modules.tenants.onboarding import onboard_tenant

    actor_id = _actor_or_none(user)
    with get_session() as session:
        try:
            result = onboard_tenant(session, body, actor_id=actor_id)
        except DuplicateTenantError as exc:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=str(exc),
            ) from exc
        except TenantLimitExceededError as exc:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=str(exc),
            ) from exc

    return _OnboardResponse(
        tenant_id=result.tenant_id,
        steps=[
            _OnboardStepResponse(name=s.name, status=s.status, detail=s.detail)
            for s in result.steps
        ],
        health=_TenantHealthResponse(
            tenant_id=result.health.tenant_id,
            overall=result.health.overall,
            checks=[
                _HealthCheckResponse(name=c.name, status=c.status, message=c.message)
                for c in result.health.checks
            ],
        ),
    )


@router.patch("/{tenant_id}", response_model=TenantRead)
def update_tenant_endpoint(
    tenant_id: uuid.UUID,
    body: TenantUpdate,
    _admin: AuthUser = Depends(require_system_admin),
) -> TenantRead:
    actor_id = _actor_or_none(_admin)
    with get_session() as session:
        try:
            tenant = update_tenant_metadata(
                session,
                tenant_id,
                name=body.name,
                display_name=body.display_name,
                settings=body.settings,
                actor_id=actor_id,
            )
        except TenantNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except DuplicateTenantError as exc:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=str(exc),
            ) from exc
        except InvalidTenantSettingsError as exc:
            # Match FastAPI's native 422 detail shape (a list of per-
            # field errors) so a client that catches both PATCH and
            # the dedicated PUT path's 422s can introspect them
            # identically. A previous draft wrapped the errors in
            # ``{"message": ..., "errors": [...]}`` which diverged
            # from PUT — caught in /security review.
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=exc.validation_error.errors(),
            ) from exc
        except RealtimeServiceNotConfigured as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
            ) from exc
        except IntegrityError as exc:
            session.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Tenant update violated a unique constraint.",
            ) from exc
        session.commit()
        session.refresh(tenant)
        return TenantRead.model_validate(tenant)


@router.get("/{tenant_id}/settings", response_model=TenantSettings)
def read_tenant_settings_endpoint(
    tenant_id: uuid.UUID,
    _admin: AuthUser = Depends(require_system_admin),
) -> TenantSettings:
    """Typed view of the tenant's settings.

    The bare ``GET /admin/tenants/{id}`` endpoint returns the raw
    ``settings_json`` dict so admin tooling can see exactly what's
    on disk. This endpoint runs the JSONB through TenantSettings
    validation — admin-facing UIs use this view so unexpected
    keys / wrong types fail loudly here rather than silently
    mis-rendering downstream.

    404 on missing OR soft-deleted tenant (matches read_tenant_endpoint).
    """
    with get_session() as session:
        tenant = get_tenant_by_id(session, tenant_id)
        if tenant is None:
            raise HTTPException(status_code=404, detail="Tenant not found")
        try:
            return parse_settings(tenant.settings_json)
        except Exception as exc:
            # On-disk corruption — surface as 500 with sanitized
            # detail. The admin diagnostic path (raw GET) still
            # works, so this isn't a dead-end.
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=(
                    "Tenant settings on-disk JSON failed validation. "
                    "Use GET /admin/tenants/{id} for the raw view."
                ),
            ) from exc


@router.put("/{tenant_id}/settings", response_model=TenantSettings)
def write_tenant_settings_endpoint(
    tenant_id: uuid.UUID,
    body: TenantSettings,
    _admin: AuthUser = Depends(require_system_admin),
) -> TenantSettings:
    """Whole-object replace of the tenant's settings.

    PATCH on the parent endpoint is "merge if you want to merge"
    (caller spreads existing settings before sending). PUT here
    is unambiguous replace — every field defaults to its empty
    state, so a payload of ``{}`` clears every quota / flag /
    description in one call. Admin UI uses PUT to avoid the merge
    footgun.

    Validates against TenantSettings: unknown keys, wrong types,
    out-of-range numeric values, malformed flag names all reject
    with 422 before the row is touched.

    Soft-deleted tenants are read-only — :func:`update_settings`
    raises TenantSettingsError, which we surface as 404 (matches
    the rest of the admin tenants router's anti-enumeration
    posture: the soft-deleted row is invisible).
    """
    with get_session() as session:
        try:
            tenant = update_settings(session, tenant_id, settings=body)
        except TenantSettingsError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except RealtimeServiceNotConfigured as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
            ) from exc
        session.commit()
        session.refresh(tenant)
        return parse_settings(tenant.settings_json)


def _flip_status(
    tenant_id: uuid.UUID,
    new_status: str,
    actor: AuthUser,
) -> TenantRead:
    """Shared body for the suspend/restore/delete endpoints."""
    actor_id = _actor_or_none(actor)
    with get_session() as session:
        try:
            tenant = set_tenant_status(session, tenant_id, new_status, actor_id=actor_id)
        except TenantNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except IllegalTenantTransitionError as exc:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=str(exc),
            ) from exc
        session.commit()
        session.refresh(tenant)
        return TenantRead.model_validate(tenant)


@router.post("/{tenant_id}/suspend", response_model=TenantRead)
def suspend_tenant_endpoint(
    tenant_id: uuid.UUID,
    _admin: AuthUser = Depends(require_system_admin),
) -> TenantRead:
    return _flip_status(tenant_id, "suspended", _admin)


@router.post("/{tenant_id}/restore", response_model=TenantRead)
def restore_tenant_endpoint(
    tenant_id: uuid.UUID,
    _admin: AuthUser = Depends(require_system_admin),
) -> TenantRead:
    return _flip_status(tenant_id, "active", _admin)


@router.delete("/{tenant_id}", response_model=TenantRead)
def delete_tenant_endpoint(
    tenant_id: uuid.UUID,
    _admin: AuthUser = Depends(require_system_admin),
) -> TenantRead:
    """Soft-delete. Stamps ``deleted_at``; the (name)/(slug)
    partial unique indexes release the identifiers for reuse.
    Returns the tombstone row so the admin UI can show
    ``status=deleted`` in the response without a follow-up
    fetch."""
    return _flip_status(tenant_id, "deleted", _admin)
