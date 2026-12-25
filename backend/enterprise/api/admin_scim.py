"""Admin endpoints for SCIM group-to-role mappings + drift report.

GET    /admin/scim/group-role-mappings                       list mappings
POST   /admin/scim/group-role-mappings                       create mapping
PATCH  /admin/scim/group-role-mappings/{mapping_id}          update mapping
DELETE /admin/scim/group-role-mappings/{mapping_id}          delete mapping
GET    /admin/scim/idp-groups                                list cached IdP-group snapshots
GET    /admin/scim/drift                                     four-bucket drift report

Reads require tenant.settings.read; every mapping write requires an administrator
(a mapping assigns admin status or Lodge-group grants, so tenant.settings.write alone
is not enough). All endpoints need the ``X-Tenant-Id`` header. The header
identifies the tenant whose SCIM surface is being inspected; the admin
user need not belong to that tenant.

Drift responses are bounded server-side (`DriftReport.truncated=True`
when any bucket hit the cap). Operators with very large IdP tenants
should narrow scope by filtering the IdP push at the source rather
than asking the report to grow unbounded.
"""

from __future__ import annotations

import uuid
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel

import backend.enterprise.scim.mappings as mapping_service
from backend.api.auth.tenant_capabilities import (
    require_administrator,
    require_tenant_capability,
)
from backend.api.deps import get_session, require_tenant_context
from backend.core.auth.base import AuthUser
from backend.enterprise.entitlements import require_scim_entitlement
from backend.enterprise.plan_entitlements import require_plan_feature
from backend.models.access.scim_group_role_mappings import (
    ScimGroupRoleMappingCreate,
    ScimGroupRoleMappingRead,
    ScimGroupRoleMappingUpdate,
)
from backend.models.access.scim_idp_groups import ScimIdpGroupRead

router = APIRouter(prefix="/admin/scim", tags=["admin"])


# ---------------------------------------------------------------------------
# Mapping CRUD
# ---------------------------------------------------------------------------


@router.get("/group-role-mappings", response_model=list[ScimGroupRoleMappingRead])
def list_mapping_endpoint(
    _user: AuthUser = Depends(require_tenant_capability("tenant.settings.read")),
    _scim: None = Depends(require_scim_entitlement),
    _plan: None = Depends(require_plan_feature("scim")),
    tenant_id: uuid.UUID = Depends(require_tenant_context),
):
    with get_session() as session:
        rows = mapping_service.list_mappings(session, tenant_id=tenant_id)
        return [ScimGroupRoleMappingRead.model_validate(r) for r in rows]


@router.post(
    "/group-role-mappings",
    response_model=ScimGroupRoleMappingRead,
    status_code=status.HTTP_201_CREATED,
)
def create_mapping_endpoint(
    body: ScimGroupRoleMappingCreate,
    user: AuthUser = Depends(require_tenant_capability("tenant.settings.write")),
    _scim: None = Depends(require_scim_entitlement),
    _plan: None = Depends(require_plan_feature("scim")),
    tenant_id: uuid.UUID = Depends(require_tenant_context),
):
    require_administrator(user, action="create an IdP group mapping")
    with get_session() as session:
        try:
            row = mapping_service.create_mapping(
                session,
                tenant_id=tenant_id,
                body=body,
                actor_id=uuid.UUID(user.user_id),
            )
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
            ) from exc
        return ScimGroupRoleMappingRead.model_validate(row)


@router.patch("/group-role-mappings/{mapping_id}", response_model=ScimGroupRoleMappingRead)
def update_mapping_endpoint(
    mapping_id: uuid.UUID,
    body: ScimGroupRoleMappingUpdate,
    user: AuthUser = Depends(require_tenant_capability("tenant.settings.write")),
    _scim: None = Depends(require_scim_entitlement),
    _plan: None = Depends(require_plan_feature("scim")),
    tenant_id: uuid.UUID = Depends(require_tenant_context),
):
    require_administrator(user, action="change an IdP group mapping")
    with get_session() as session:
        try:
            row = mapping_service.update_mapping(
                session, tenant_id=tenant_id, mapping_id=mapping_id, body=body
            )
        except mapping_service.MappingNotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
            ) from exc
        return ScimGroupRoleMappingRead.model_validate(row)


@router.delete("/group-role-mappings/{mapping_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_mapping_endpoint(
    mapping_id: uuid.UUID,
    user: AuthUser = Depends(require_tenant_capability("tenant.settings.write")),
    _scim: None = Depends(require_scim_entitlement),
    _plan: None = Depends(require_plan_feature("scim")),
    tenant_id: uuid.UUID = Depends(require_tenant_context),
):
    require_administrator(user, action="delete an IdP group mapping")
    with get_session() as session:
        deleted = mapping_service.delete_mapping(
            session, tenant_id=tenant_id, mapping_id=mapping_id
        )
    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Mapping {mapping_id} not found in tenant {tenant_id}.",
        )


# ---------------------------------------------------------------------------
# Cached IdP-group snapshots (read-only — written by /scim/v2/Groups)
# ---------------------------------------------------------------------------


@router.get("/idp-groups", response_model=list[ScimIdpGroupRead])
def list_idp_groups(
    _user: AuthUser = Depends(require_tenant_capability("tenant.settings.read")),
    _scim: None = Depends(require_scim_entitlement),
    _plan: None = Depends(require_plan_feature("scim")),
    tenant_id: uuid.UUID = Depends(require_tenant_context),
    limit: int = 200,
):
    """Return the cached snapshot of IdP groups pushed via SCIM.

    Bounded by ``limit`` (max 500) so an admin probing a tenant with
    tens of thousands of groups doesn't render an oversized payload.
    """
    if limit < 1 or limit > 500:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="limit must be between 1 and 500.",
        )
    from sqlmodel import col, select

    from backend.models.access.scim_idp_groups import ScimIdpGroup

    with get_session() as session:
        rows = session.scalars(
            select(ScimIdpGroup)
            .where(col(ScimIdpGroup.tenant_id) == tenant_id)
            .order_by(col(ScimIdpGroup.display_name))
            .limit(limit)
        ).all()
        return [ScimIdpGroupRead.model_validate(r) for r in rows]


# ---------------------------------------------------------------------------
# Drift report
# ---------------------------------------------------------------------------


class _DriftEntry(BaseModel):
    label: str
    detail: str
    idp_group_id: Optional[str] = None
    user_id: Optional[uuid.UUID] = None


class _DriftReport(BaseModel):
    unmapped_idp_groups: list[_DriftEntry]
    stale_mappings: list[_DriftEntry]
    role_mismatches: list[_DriftEntry]
    unprovisioned_members: list[_DriftEntry]
    truncated: bool


@router.get("/drift", response_model=_DriftReport)
def drift_endpoint(
    _user: AuthUser = Depends(require_tenant_capability("tenant.settings.read")),
    _scim: None = Depends(require_scim_entitlement),
    _plan: None = Depends(require_plan_feature("scim")),
    tenant_id: uuid.UUID = Depends(require_tenant_context),
    stale_days: int = 7,
):
    """Run the four-bucket drift report. Operators read this to see
    which IdP groups need a mapping configured, which mappings are
    pointing at IdP groups the IdP no longer pushes, which users have
    a role state that doesn't match their IdP membership, and which
    IdP-group members never finished provisioning.
    """
    if stale_days < 1 or stale_days > 365:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="stale_days must be between 1 and 365.",
        )
    with get_session() as session:
        report = mapping_service.build_drift_report(
            session, tenant_id=tenant_id, stale_days=stale_days
        )
        return _DriftReport(
            unmapped_idp_groups=[_DriftEntry(**e.__dict__) for e in report.unmapped_idp_groups],
            stale_mappings=[_DriftEntry(**e.__dict__) for e in report.stale_mappings],
            role_mismatches=[_DriftEntry(**e.__dict__) for e in report.role_mismatches],
            unprovisioned_members=[_DriftEntry(**e.__dict__) for e in report.unprovisioned_members],
            truncated=report.truncated,
        )
