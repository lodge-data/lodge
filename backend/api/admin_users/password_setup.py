"""Admin password setup link route."""

from __future__ import annotations

import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel

from backend.api.admin_users.common import (
    actor_user_id,
    deliver_setup_link_email,
)
from backend.api.auth.tenant_capabilities import (
    require_administrator,
    require_tenant_capability,
)
from backend.api.deps import assert_row_tenant_visible, get_or_404, get_session
from backend.core.auth.base import AuthUser
from backend.core.auth.password_setup import (
    build_password_setup_path,
    issue_password_setup_token,
)
from backend.core.ops.audit_log import record_event
from backend.models.access.users import User

router = APIRouter()


class PasswordSetupLinkResponse(BaseModel):
    # Present ONLY when the link was not emailed (copy-the-link flow);
    # an emailed token's link is never echoed back for out-of-band
    # relaying, since consuming it stamps email_verified_at.
    setup_path: str | None
    expires_at: datetime
    # Same contract (and field names) as UserCreateResponse: False +
    # error set means a sender is configured but the send failed; False
    # + no error means no email delivery (copy-the-link flow).
    setup_email_sent: bool = False
    setup_email_error: str | None = None


@router.post(
    "/users/{user_id}/password-setup-link",
    response_model=PasswordSetupLinkResponse,
)
async def issue_user_password_setup_link(
    user_id: uuid.UUID,
    request: Request,
    _admin: AuthUser = Depends(require_tenant_capability("tenant.user.manage")),
) -> PasswordSetupLinkResponse:
    from backend.core.auth.tokens import (
        RedisRevocationUnavailable,
        revoke_all_sessions_for_user,
    )

    if str(user_id) == _admin.user_id:
        raise HTTPException(
            status_code=400,
            detail="Cannot reset your own password from the admin console.",
        )
    # A setup link hands its issuer the target account outright.
    require_administrator(_admin, action="issue a password setup link")

    with get_session() as session:
        user = get_or_404(session, User, user_id, detail="User not found")
        assert_row_tenant_visible(user.tenant_id, detail="User not found")
        from backend.api.admin_users.common import require_admin_authority_over

        require_admin_authority_over(session, _admin, user)
        if user.auth_provider != "local":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Password setup links are only available for local password users.",
            )
        try:
            await revoke_all_sessions_for_user(str(user_id))
        except RedisRevocationUnavailable as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Session-revocation store is unavailable; please retry shortly.",
            ) from exc
        user.force_password_change = True
        plaintext, setup_token = issue_password_setup_token(
            session,
            user=user,
            created_by_user_id=actor_user_id(_admin),
        )
        session.add(user)
        session.commit()
        session.refresh(setup_token)
        setup_path = build_password_setup_path(plaintext)
        # Email AFTER the commit so a provider failure can never roll
        # back the reissue; the admin UI falls back to copying the link.
        email_sent, email_error = await deliver_setup_link_email(
            session,
            user=user,
            setup_token=setup_token,
            setup_path=setup_path,
        )
        record_event(
            session=session,
            event_type="admin.user.password_setup_link",
            actor=_admin,
            target_type="user",
            target_id=str(user.id),
            ip_address=request.client.host if request.client else None,
            user_agent=request.headers.get("user-agent"),
            details={"email": user.email, "setup_email_sent": email_sent},
        )
        return PasswordSetupLinkResponse(
            setup_path=None if email_sent else setup_path,
            expires_at=setup_token.expires_at,
            setup_email_sent=email_sent,
            setup_email_error=email_error,
        )
