"""An administrator starts a login email change for a member of their organization.

POST /admin/users/{user_id}/email-change

The administrator names the new address, but the change only happens when
someone opens the link sent to it (``backend.core.auth.email_change``). An
administrator can never set an address directly. Whoever controls the new
address then controls the account's email, the same authority a password
setup link hands its issuer, so only an administrator may start one, and only
for an account in their own organization.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field

from backend.api.auth.tenant_capabilities import require_administrator, require_tenant_capability
from backend.api.deps import assert_row_tenant_visible, get_or_404, get_session
from backend.api.email_change_support import check_start_rate, start_and_deliver
from backend.core.auth.base import AuthUser
from backend.models.access.users import User

router = APIRouter()


class AdminEmailChangeBody(BaseModel):
    new_email: str = Field(min_length=3, max_length=320)


class AdminEmailChangeResponse(BaseModel):
    new_email: str
    expires_at: datetime


@router.post("/users/{user_id}/email-change", response_model=AdminEmailChangeResponse)
def start_member_email_change(
    user_id: uuid.UUID,
    body: AdminEmailChangeBody,
    request: Request,
    admin: AuthUser = Depends(require_tenant_capability("tenant.user.manage")),
) -> AdminEmailChangeResponse:
    if str(user_id) == admin.user_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Change your own email from your account settings.",
        )
    require_administrator(admin, action="change a member's login email")
    with get_session() as session:
        member = get_or_404(session, User, user_id, detail="User not found")
        assert_row_tenant_visible(member.tenant_id, detail="User not found")
        from backend.api.admin_users.common import require_admin_authority_over

        require_admin_authority_over(session, admin, member)
        check_start_rate(member.id, request)
        started = start_and_deliver(
            session, account=member, new_email=body.new_email, requester=admin, request=request
        )
        session.commit()
        return AdminEmailChangeResponse(
            new_email=started.request.new_email, expires_at=started.request.expires_at
        )


__all__ = ["router"]
