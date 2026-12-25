"""System-admin review of self-serve signups, and acceptance of verified legacy requests."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, ConfigDict
from sqlmodel import col, select

from backend.api.admin_users.common import deliver_setup_link_email
from backend.api.auth import require_system_admin
from backend.api.deps import get_session
from backend.core.auth.base import AuthUser
from backend.core.ops.audit_log import record_event
from backend.models.access.self_serve_signups import SelfServeSignup
from backend.modules.tenants.self_serve import (
    SelfServeSignupError,
    SelfServeUnavailableError,
)
from backend.modules.tenants.self_serve_managed import accept_and_provision

router = APIRouter(prefix="/admin/self-serve-signups", tags=["admin", "self-serve"])
SignupStatus = Literal["pending", "verified", "accepted", "provisioning", "provisioned"]


class SelfServeSignupRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: str
    display_name: str
    company: str
    role: str
    team_size: str
    country_code: str
    intended_workflow: str
    referral_source: str | None
    referral_code: str | None = None
    referral_status: str | None = None
    referral_tenant_id: uuid.UUID | None = None
    referral_app_workspace_id: uuid.UUID | None = None
    utm_source: str | None = None
    utm_medium: str | None = None
    utm_campaign: str | None = None
    first_touch_at: datetime | None = None
    starting_use_case: str | None
    terms_version: str
    terms_accepted_at: datetime
    verified_at: datetime | None
    accepted_at: datetime | None
    accepted_by_user_id: uuid.UUID | None
    accepted_by_email: str | None
    status: str
    tenant_id: uuid.UUID | None
    user_id: uuid.UUID | None
    project_id: uuid.UUID | None
    created_at: datetime
    updated_at: datetime


class SelfServeAcceptanceResponse(BaseModel):
    signup: SelfServeSignupRead
    setup_path: str | None
    setup_expires_at: datetime
    setup_email_sent: bool
    setup_email_error: str | None


@router.get("", response_model=list[SelfServeSignupRead])
def list_self_serve_signups(
    # Repeat ``status`` to list several, e.g. ``?status=pending&status=verified``.
    signup_statuses: list[SignupStatus] = Query(default=["verified"], alias="status"),
    _admin: AuthUser = Depends(require_system_admin),
) -> list[SelfServeSignup]:
    with get_session() as session:
        return list(
            session.exec(
                select(SelfServeSignup)
                .where(col(SelfServeSignup.status).in_(signup_statuses))
                .order_by(col(SelfServeSignup.created_at))
            ).all()
        )


@router.post("/{signup_id}/accept", response_model=SelfServeAcceptanceResponse)
async def accept_self_serve_signup(
    signup_id: uuid.UUID,
    request: Request,
    admin: AuthUser = Depends(require_system_admin),
) -> SelfServeAcceptanceResponse:
    with get_session() as session:
        try:
            signup, user, setup_path, setup_token = accept_and_provision(
                session,
                signup_id=signup_id,
                accepted_by_user_id=uuid.UUID(admin.user_id),
                accepted_by_email=admin.email,
            )
        except SelfServeUnavailableError as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=str(exc),
            ) from exc
        except SelfServeSignupError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

        email_sent, email_error = await deliver_setup_link_email(
            session,
            user=user,
            setup_token=setup_token,
            setup_path=setup_path,
        )
        record_event(
            session=session,
            event_type="admin.self_serve_signup.accept",
            actor=admin,
            target_type="self_serve_signup",
            target_id=str(signup.id),
            ip_address=request.client.host if request.client else None,
            user_agent=request.headers.get("user-agent"),
            details={
                "email": signup.email,
                "tenant_id": str(signup.tenant_id),
                "user_id": str(signup.user_id),
                "project_id": str(signup.project_id),
                "setup_email_sent": email_sent,
            },
        )
        return SelfServeAcceptanceResponse(
            signup=SelfServeSignupRead.model_validate(signup),
            setup_path=None if email_sent else setup_path,
            setup_expires_at=setup_token.expires_at,
            setup_email_sent=email_sent,
            setup_email_error=email_error,
        )


__all__ = ["router"]
