"""System-admin counts of self-serve signups by the app that referred them.

A published app's "Built with Lodge" badge carries the app's referral code to
Lodge signup. ``GET /admin/self-serve-signups/referrals`` counts the signups
each referring organization and app brought, and how many of them became an
organization, plus one row for codes that named no app.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlmodel import Session, col

from backend.api.auth import require_system_admin
from backend.api.deps import get_session
from backend.core.auth.base import AuthUser
from backend.models.access.self_serve_signups import SelfServeSignup
from backend.models.tenants.tenants import Tenant
from backend.models.workspaces.app import AppWorkspace
from backend.modules.tenants.self_serve_attribution import REFERRAL_RESOLVED

router = APIRouter(prefix="/admin/self-serve-signups", tags=["admin", "self-serve"])


class SelfServeReferralCount(BaseModel):
    #: ``resolved`` for a code that named an app; ``unresolved`` for the rest.
    referral_status: str
    referral_tenant_id: uuid.UUID | None
    tenant_name: str | None
    referral_app_workspace_id: uuid.UUID | None
    app_name: str | None
    signups: int
    provisioned: int


def _referral_counts(session: Session) -> list[SelfServeReferralCount]:
    status = col(SelfServeSignup.referral_status)
    tenant_id = col(SelfServeSignup.referral_tenant_id)
    app_id = col(SelfServeSignup.referral_app_workspace_id)
    tenant_display, tenant_name = col(Tenant.display_name), col(Tenant.name)
    app_name = col(AppWorkspace.name)
    provisioned = func.count().filter(col(SelfServeSignup.status) == "provisioned")
    statement = (
        select(
            status,
            tenant_id,
            func.coalesce(tenant_display, tenant_name),
            app_id,
            app_name,
            func.count(),
            provisioned,
        )
        .select_from(SelfServeSignup)
        .outerjoin(Tenant, col(Tenant.id) == tenant_id)
        .outerjoin(AppWorkspace, col(AppWorkspace.id) == app_id)
        .where(status.is_not(None))
        .group_by(status, tenant_id, tenant_display, tenant_name, app_id, app_name)
        .order_by(status != REFERRAL_RESOLVED, func.count().desc())
    )
    return [
        SelfServeReferralCount(
            referral_status=row_status,
            referral_tenant_id=row_tenant_id,
            tenant_name=row_tenant_name,
            referral_app_workspace_id=row_app_id,
            app_name=row_app_name,
            signups=signups,
            provisioned=provisioned_count,
        )
        for (
            row_status,
            row_tenant_id,
            row_tenant_name,
            row_app_id,
            row_app_name,
            signups,
            provisioned_count,
        ) in session.execute(statement).all()
    ]


@router.get("/referrals", response_model=list[SelfServeReferralCount])
def list_self_serve_referrals(
    _admin: AuthUser = Depends(require_system_admin),
) -> list[SelfServeReferralCount]:
    """Signups per referring organization and app: resolved referrals first, most first."""

    with get_session() as session:
        return _referral_counts(session)


__all__ = ["SelfServeReferralCount", "router"]
