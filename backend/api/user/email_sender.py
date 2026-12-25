"""Authenticated self-service API for a user's personal email account."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict

from backend.api.auth import get_current_user
from backend.api.deps import get_session, parse_actor
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import get_tenant_id
from backend.modules.communications.email_i18n import email_copy
from backend.modules.communications.email_sender import EmailDeliveryError
from backend.modules.communications.gmail_login_sender import list_gmail_logins
from backend.modules.communications.user_email_identity import (
    EmailIdentityError,
    UserEmailAccount,
    clear_user_email_account,
    clear_user_email_secret,
    get_user_email_account,
    send_personal_email,
    set_user_email_account,
    set_user_email_secret,
)
from backend.modules.tenants.locales import get_tenant_default_locale, get_user_locale

router = APIRouter(prefix="/users/me/email-sender", tags=["users", "email"])


class PersonalEmailSettings(BaseModel):
    provider: Optional[Literal["resend", "gmail"]] = None
    from_address: Optional[str] = None
    reply_to: Optional[str] = None
    #: The mailbox Google reported for the chosen Gmail login (read-only).
    gmail_address: Optional[str] = None
    gmail_account_id: Optional[uuid.UUID] = None
    resend_api_key_configured: bool = False
    resend_api_key_updated_at: Optional[datetime] = None
    ready: bool = False


class UpdatePersonalEmailSettings(BaseModel):
    provider: Optional[Literal["resend", "gmail"]] = None
    from_address: Optional[str] = None
    reply_to: Optional[str] = None
    #: One of the caller's own Gmail connector logins (see ``/gmail-logins``).
    gmail_account_id: Optional[uuid.UUID] = None


class PersonalGmailLogin(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    display_name: str
    status: str
    can_send: bool
    #: A project whose Connections page opens this login, to allow sending or
    #: reconnect; ``None`` when no connection the caller can reach uses it.
    project_id: Optional[uuid.UUID] = None
    created_at: datetime


class PersonalGmailLogins(BaseModel):
    logins: list[PersonalGmailLogin]


class SetPersonalEmailSecret(BaseModel):
    value: str


class PersonalEmailTest(BaseModel):
    to: str


class PersonalEmailTestResult(BaseModel):
    delivered: bool
    provider: str
    provider_message_id: Optional[str] = None


def _tenant_id(user: AuthUser):
    return user.tenant_id if user.tenant_id is not None else get_tenant_id()


def _require_signed_in_user(user: AuthUser) -> None:
    """Connector logins are chosen by their signed-in owner, as on the
    Connections page: never by a scoped API token or a non-user principal."""
    if user.granted_scopes is not None or user.principal_kind != "user":
        raise HTTPException(status_code=403, detail="Sign in to choose a Gmail connection.")


def _response(account: UserEmailAccount) -> PersonalEmailSettings:
    return PersonalEmailSettings(
        provider=account.provider,
        from_address=account.from_address,
        reply_to=account.reply_to,
        gmail_address=account.gmail_address,
        gmail_account_id=account.gmail_account_id,
        resend_api_key_configured=account.resend_api_key_configured,
        resend_api_key_updated_at=account.resend_api_key_updated_at,
        ready=account.ready,
    )


@router.get("", response_model=PersonalEmailSettings)
def get_my_email_sender(
    user: AuthUser = Depends(get_current_user),
) -> PersonalEmailSettings:
    with get_session() as session:
        return _response(
            get_user_email_account(
                session,
                parse_actor(user),
                tenant_id=_tenant_id(user),
                enforce_tenant=True,
            )
        )


@router.put("", response_model=PersonalEmailSettings)
def update_my_email_sender(
    body: UpdatePersonalEmailSettings,
    user: AuthUser = Depends(get_current_user),
) -> PersonalEmailSettings:
    with get_session() as session:
        current = get_user_email_account(
            session, parse_actor(user), tenant_id=_tenant_id(user), enforce_tenant=True
        )
        if body.gmail_account_id not in (None, current.gmail_account_id):
            _require_signed_in_user(user)
        try:
            account = set_user_email_account(
                session,
                user_id=parse_actor(user),
                tenant_id=_tenant_id(user),
                provider=body.provider,
                from_address=body.from_address,
                reply_to=body.reply_to,
                gmail_account_id=body.gmail_account_id,
            )
        except EmailIdentityError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(exc),
            ) from exc
        session.commit()
        return _response(account)


@router.get("/gmail-logins", response_model=PersonalGmailLogins)
def list_my_gmail_logins(
    user: AuthUser = Depends(get_current_user),
) -> PersonalGmailLogins:
    """The caller's own Gmail connector logins a personal account can send from."""
    _require_signed_in_user(user)
    with get_session() as session:
        logins = list_gmail_logins(session, user_id=parse_actor(user), tenant_id=_tenant_id(user))
    return PersonalGmailLogins(
        logins=[PersonalGmailLogin.model_validate(login) for login in logins]
    )


@router.put("/secrets/{key:path}", response_model=PersonalEmailSettings)
def set_my_email_sender_secret(
    key: str,
    body: SetPersonalEmailSecret,
    user: AuthUser = Depends(get_current_user),
) -> PersonalEmailSettings:
    with get_session() as session:
        try:
            account = set_user_email_secret(
                session,
                user_id=parse_actor(user),
                tenant_id=_tenant_id(user),
                key=key,
                value=body.value,
            )
        except EmailIdentityError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        session.commit()
        return _response(account)


@router.delete("/secrets/{key:path}", response_model=PersonalEmailSettings)
def clear_my_email_sender_secret(
    key: str,
    user: AuthUser = Depends(get_current_user),
) -> PersonalEmailSettings:
    with get_session() as session:
        try:
            account = clear_user_email_secret(
                session,
                user_id=parse_actor(user),
                key=key,
            )
        except EmailIdentityError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        session.commit()
        return _response(account)


@router.post("/test-send", response_model=PersonalEmailTestResult)
def test_my_email_sender(
    body: PersonalEmailTest,
    user: AuthUser = Depends(get_current_user),
) -> PersonalEmailTestResult:
    with get_session() as session:
        user_id = parse_actor(user)
        tenant_id = _tenant_id(user)
        account = get_user_email_account(session, user_id, tenant_id=tenant_id, enforce_tenant=True)
        if account.provider == "gmail":
            # Mail to any address as the user's own mailbox: a signed-in owner
            # only, as for choosing the login.
            _require_signed_in_user(user)
        preference = get_user_locale(session, user_id=user_id).locale_preference
        copy = email_copy(preference or get_tenant_default_locale(session, tenant_id=tenant_id))
        try:
            result = send_personal_email(
                session,
                user_id=user_id,
                tenant_id=tenant_id,
                to=body.to,
                subject=copy.personal_test_subject,
                text=copy.personal_test_body,
            )
        except EmailDeliveryError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(exc),
            ) from exc
    return PersonalEmailTestResult(
        delivered=True,
        provider=str(result.get("provider") or ""),
        provider_message_id=(
            str(result["provider_message_id"]) if result.get("provider_message_id") else None
        ),
    )


@router.delete("", response_model=PersonalEmailSettings)
def clear_my_email_sender(
    user: AuthUser = Depends(get_current_user),
) -> PersonalEmailSettings:
    with get_session() as session:
        clear_user_email_account(session, parse_actor(user))
        session.commit()
    return PersonalEmailSettings()


__all__ = ["router"]
