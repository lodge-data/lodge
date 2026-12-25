"""Changing your own login email, and confirming a change from its emailed link.

GET    /auth/email-change          what the settings page shows: the email, how
                                   to confirm it is you, and any pending change
POST   /auth/email-change          start a change (confirming it is you first)
DELETE /auth/email-change          cancel the pending change
POST   /auth/email-change/confirm  open the emailed link; public, the token is the proof

The change itself, its refusals and its link live in
``backend.core.auth.email_change``. An administrator starts one for a member
through ``backend.api.admin_users.email_change``; both start routes share
``backend.api.email_change_support``.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime

from anyio import from_thread
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field
from sqlmodel import Session

from backend.api.auth.dependencies import get_current_user
from backend.api.client_address import client_address
from backend.api.deps import get_session
from backend.api.email_change_support import (
    check_rate,
    check_start_rate,
    email_change_http_error,
    start_and_deliver,
)
from backend.core.auth.base import AuthUser
from backend.core.auth.email_change import (
    EmailChangeError,
    ReauthMethod,
    cancel_email_change,
    change_refusal,
    confirm_email_change,
    pending_request,
    reauth_method,
)
from backend.core.auth.local import verify_password
from backend.core.auth.reauth import consume_reauth_token
from backend.core.auth.sessions import revoke_all_for_user_admin
from backend.core.auth.tokens import RedisRevocationUnavailable, revoke_all_sessions_for_user
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ops.audit_log import record_auth_failure, record_event
from backend.models.access.users import User
from backend.modules.communications.email_change_email import send_email_changed_notice
from backend.modules.communications.email_sender import EmailDeliveryError

logger = logging.getLogger(__name__)
router = APIRouter()

#: Link openings one address may try per hour.
_CONFIRMS_PER_IP_PER_HOUR = 30


class PendingEmailChange(BaseModel):
    new_email: str
    expires_at: datetime
    requested_by_administrator: bool


class EmailChangeStatus(BaseModel):
    email: str
    #: How the person confirms it is them: their password, or signing in
    #: again with Google or Microsoft. None when only an administrator can
    #: start the change.
    reauth_method: ReauthMethod | None
    #: Why this account's email cannot change at all, when it cannot.
    refusal: str | None
    pending: PendingEmailChange | None


class EmailChangeBody(BaseModel):
    new_email: str = Field(min_length=3, max_length=320)
    current_password: str | None = Field(default=None, max_length=256)
    reauth_token: str | None = Field(default=None, max_length=4096)


class ConfirmEmailChangeBody(BaseModel):
    token: str = Field(min_length=16, max_length=256)


class ConfirmedEmailChange(BaseModel):
    email: str


def _status(session: Session, user: User) -> EmailChangeStatus:
    pending = pending_request(session, user.id)
    return EmailChangeStatus(
        email=user.email,
        reauth_method=reauth_method(user),
        refusal=change_refusal(user),
        pending=None
        if pending is None
        else PendingEmailChange(
            new_email=pending.new_email,
            expires_at=pending.expires_at,
            requested_by_administrator=pending.by_administrator,
        ),
    )


def _own_account(session: Session, user: AuthUser) -> User:
    row = session.get(User, uuid.UUID(user.user_id))
    if row is None or not row.is_active:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User not found")
    return row


def _confirm_it_is_them(
    session: Session, account: User, body: EmailChangeBody, request: Request
) -> None:
    method = reauth_method(account)
    if method is None:
        refusal = change_refusal(account) or (
            "This account cannot confirm it is you here. Ask an administrator of "
            "your organization to send the change."
        )
        raise email_change_http_error(EmailChangeError("not_changeable", refusal))
    if method == "password":
        proven = bool(
            body.current_password
            and account.hashed_password
            and verify_password(body.current_password, account.hashed_password)
        )
        reason, message = "invalid_password", "Current password is incorrect."
    else:
        proven = False
        if body.reauth_token:
            try:
                proven = from_thread.run(consume_reauth_token, body.reauth_token, account)
            except RedisRevocationUnavailable as exc:
                raise HTTPException(status_code=503, detail="Please retry shortly.") from exc
        reason = "reauth_expired"
        message = "Sign in again to confirm it is you, then try within 10 minutes."
    if proven:
        return
    record_auth_failure(
        session=session,
        event_type="auth.email_change.failure",
        actor_email=account.email,
        reason=reason,
        ip_address=client_address(request),
        user_agent=request.headers.get("user-agent"),
    )
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail={"code": "reauth_failed", "message": message},
    )


@router.get("/email-change", response_model=EmailChangeStatus)
def get_email_change(user: AuthUser = Depends(get_current_user)) -> EmailChangeStatus:
    with get_session() as session:
        return _status(session, _own_account(session, user))


@router.post("/email-change", response_model=EmailChangeStatus)
def request_email_change(
    body: EmailChangeBody, request: Request, user: AuthUser = Depends(get_current_user)
) -> EmailChangeStatus:
    check_start_rate(uuid.UUID(user.user_id), request)
    with get_session() as session:
        account = _own_account(session, user)
        _confirm_it_is_them(session, account, body, request)
        started = start_and_deliver(
            session, account=account, new_email=body.new_email, requester=user, request=request
        )
        response = EmailChangeStatus(
            email=account.email,
            reauth_method=reauth_method(account),
            refusal=None,
            pending=PendingEmailChange(
                new_email=started.request.new_email,
                expires_at=started.request.expires_at,
                requested_by_administrator=False,
            ),
        )
        session.commit()
        return response


@router.delete("/email-change", status_code=status.HTTP_204_NO_CONTENT)
def cancel_own_email_change(
    request: Request, user: AuthUser = Depends(get_current_user)
) -> Response:
    with get_session() as session:
        account = _own_account(session, user)
        if not cancel_email_change(session, account.id):
            raise HTTPException(status_code=404, detail="There is no pending email change.")
        record_event(
            session=session,
            event_type="auth.email_change.cancelled",
            actor=user,
            target_type="user",
            target_id=str(account.id),
            ip_address=client_address(request),
            user_agent=request.headers.get("user-agent"),
            required=True,
            defer_commit=True,
        )
        session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/email-change/confirm", response_model=ConfirmedEmailChange)
def confirm_own_email_change(
    body: ConfirmEmailChangeBody, request: Request
) -> ConfirmedEmailChange:
    """Make the change and sign the account out everywhere.

    Every session and refresh token is revoked, the same as a password
    reset, so a session opened under the old address cannot outlive it.
    """
    ip = client_address(request)
    check_rate("email-change-confirm", ((f"ip:{ip}", 3600, _CONFIRMS_PER_IP_PER_HOUR),))
    with get_session() as session:
        try:
            changed = confirm_email_change(session, body.token)
        except EmailChangeError as exc:
            raise email_change_http_error(exc) from exc
        account = changed.user
        try:
            from_thread.run(revoke_all_sessions_for_user, str(account.id))
        except RedisRevocationUnavailable as exc:
            session.rollback()
            raise HTTPException(status_code=503, detail="Please retry shortly.") from exc
        with tenant_scope(account.tenant_id):
            record_event(
                session=session,
                event_type="auth.email_change.confirmed",
                actor_email=changed.new_email,
                target_type="user",
                target_id=str(account.id),
                ip_address=ip,
                user_agent=request.headers.get("user-agent"),
                details={
                    "old_email": changed.old_email,
                    "new_email": changed.new_email,
                    "by_administrator": changed.by_administrator,
                },
                required=True,
                defer_commit=True,
            )
        # Commits the change, the audit event and the revoked session rows together.
        revoke_all_for_user_admin(session, user_id=account.id)
        session.commit()
        try:
            send_email_changed_notice(
                session,
                user=account,
                old_email=changed.old_email,
                new_email=changed.new_email,
                changed_at=changed.changed_at,
            )
        except EmailDeliveryError:
            logger.exception("The login email change notice to the old address failed")
        return ConfirmedEmailChange(email=changed.new_email)


__all__ = ["router"]
