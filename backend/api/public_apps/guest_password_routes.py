"""Password sign-in of a hosted app's guests, and setting that password.

* ``POST /public-apps/{link}/guest/continue`` is the sign-in card's first
  step: one email field for guests and members alike. It answers the same 202
  for every address and, after answering, emails a link to an invited guest
  who has no password yet. Whether the address is a guest, a member or nobody
  is never told.
* ``POST /public-apps/{link}/guest/password-session`` signs a guest in with
  email, password and authenticator code. Sent without a code it answers
  ``code_required`` only when the password is right. Every failure is the same
  401, and attempts are limited per address and per email (429 when spent).
* ``GET /public-apps/{link}/guest/credentials`` tells the signed-in guest
  whether they have a password and whether this session may reset it.
* ``POST /public-apps/{link}/guest/credentials`` stages a new password, and
  for a first password or a reset a new authenticator, shown once.
* ``POST /public-apps/{link}/guest/credentials/confirm`` makes the staged
  change live with a code from the authenticator and ends the guest's other
  sessions.

Like link sign-in, these exist only for hosted apps whose access mode is
``guest_link``; any other app answers the same 404 as an unknown link. The
credential routes need the guest's own Lodge-issued session. No password,
code or recovery code is logged or put in an audit row.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlmodel import Session

from backend.api.client_address import client_address
from backend.api.public_apps.guest_routes import (
    GuestSessionIssued,
    deliver_guest_link,
    guest_link_app,
)
from backend.api.public_apps.scope import (
    NO_STORE_HEADERS,
    PublicAppRequest,
    admitted_public_app,
    public_app_entry,
    public_not_found,
)
from backend.core.db.session import get_session
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ops.audit_log import record_event
from backend.models.access.guests import Guest, GuestSession
from backend.modules.guests import passwords
from backend.modules.guests.grant_wait import wait_for_guest_grants
from backend.modules.guests.identity import normalized_email
from backend.modules.guests.password_limits import (
    AttemptsExhausted,
    LimiterUnavailable,
    count_attempt,
)
from backend.modules.guests.password_sign_in import PasswordSignIn, sign_in_with_password

router = APIRouter(prefix="/public-apps", tags=["public-apps"])

#: Longest password field accepted before any check; the rules refuse more
#: than 72 bytes, so this only bounds the request.
_PASSWORD_FIELD_MAX = 256
CODE_REQUIRED = {
    "code": "code_required",
    "message": "Enter the code from your authenticator app.",
}
SIGN_IN_FAILED = {
    "code": "password_sign_in_failed",
    "message": (
        "That email, password and code do not match. Try again, or get a sign-in link by email."
    ),
}


class PasswordSessionRequest(BaseModel):
    email: str = Field(max_length=320)
    password: str = Field(max_length=_PASSWORD_FIELD_MAX)
    #: A 6-digit authenticator code or a single-use recovery code. Empty for
    #: the password step, which asks for the code only when the password is right.
    code: str = Field(default="", max_length=32)


class ContinueRequest(BaseModel):
    email: str = Field(max_length=320)


class ContinueAccepted(BaseModel):
    status: Literal["accepted"] = "accepted"


class CredentialStatus(BaseModel):
    password_set: bool
    #: This session began by an emailed link or Google moments ago, so it may
    #: set a new password without the current one.
    can_reset: bool


class CredentialChangeRequest(BaseModel):
    password: str = Field(max_length=_PASSWORD_FIELD_MAX)
    #: Needed to change a password unless the session may reset it.
    current_password: str | None = Field(default=None, max_length=_PASSWORD_FIELD_MAX)


class AuthenticatorSetup(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    secret: str
    provisioning_uri: str
    qr_svg_data_url: str


class CredentialChangeStarted(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    kind: Literal["set", "changed", "reset"]
    #: Confirm with a code before this or start again.
    expires_at: datetime
    #: A new authenticator to add, shown once; ``null`` when the current one is kept.
    authenticator: AuthenticatorSetup | None
    #: New single-use recovery codes, shown once; ``null`` when the current ones are kept.
    recovery_codes: list[str] | None


class CredentialConfirmRequest(BaseModel):
    code: str = Field(max_length=32)


class CredentialChanged(BaseModel):
    kind: Literal["set", "changed", "reset"]
    #: The guest's other sessions this change ended.
    sessions_ended: int


def _refused(status: int, code: str, message: str, **headers: str) -> HTTPException:
    return HTTPException(
        status_code=status,
        detail={"code": code, "message": message},
        headers={**NO_STORE_HEADERS, **headers},
    )


async def count_password_attempt(address: str, email: str) -> None:
    """Count the attempt off the event loop: the Redis client blocks."""

    try:
        await asyncio.to_thread(count_attempt, address=address, email=email)
    except AttemptsExhausted as exc:
        raise _refused(
            429,
            "too_many_attempts",
            "Too many tries. Wait a few minutes, or get a sign-in link by email.",
            **{"Retry-After": str(exc.retry_after)},
        ) from None
    except LimiterUnavailable:
        raise _refused(
            503,
            "sign_in_unavailable",
            "Password sign-in is unavailable right now. Get a sign-in link by email.",
        ) from None


def _audit(
    session: Session,
    event: str,
    guest_id: uuid.UUID | None,
    *,
    outcome: Literal["success", "failure"] = "success",
    ip_address: str | None = None,
    **details: Any,
) -> None:
    record_event(
        session=session,
        event_type=f"guest.{event}",
        outcome=outcome,
        target_type="guest" if guest_id else None,
        target_id=str(guest_id) if guest_id else None,
        ip_address=ip_address,
        details=details,
    )


def password_sign_in(
    tenant_id: uuid.UUID | None,
    workspace_id: uuid.UUID,
    body: PasswordSessionRequest,
    address: str,
) -> PasswordSignIn:
    """Sign the guest in to one app of ``tenant_id`` by password, audited either way."""

    if tenant_id is None:
        raise public_not_found()
    with get_session() as session, tenant_scope(tenant_id):
        outcome = sign_in_with_password(
            session,
            email=body.email,
            password=body.password,
            code=body.code,
            tenant_id=tenant_id,
            app_workspace_id=workspace_id,
        )
        common: dict[str, Any] = {"ip_address": address, "app_workspace_id": str(workspace_id)}
        if outcome.failure == "code_required":
            # Only the password step passed; nothing is issued or failed yet.
            pass
        elif outcome.issued is not None:
            if outcome.recovery_codes_left is not None:
                common["recovery_code_used"] = True
                common["recovery_codes_left"] = outcome.recovery_codes_left
            _audit(session, "signed_in", outcome.guest_id, method="password", **common)
        else:
            failed: dict[str, Any] = {"outcome": "failure", **common}
            _audit(
                session,
                "password_sign_in_failed",
                outcome.guest_id,
                reason=outcome.failure,
                **failed,
            )
            if outcome.locked_now:
                _audit(session, "password_locked_out", outcome.guest_id, **failed)
        session.commit()
    if outcome.issued is not None and outcome.guest_id is not None:
        wait_for_guest_grants(tenant_id, outcome.guest_id)
    return outcome


@router.post(
    "/{token}/guest/password-session",
    response_model=GuestSessionIssued,
    operation_id="public_app_guest_password_session",
    responses={401: {"description": "The email, password and code do not match."}},
)
async def password_session(
    body: PasswordSessionRequest,
    request: Request,
    app: PublicAppRequest = Depends(public_app_entry),
) -> JSONResponse:
    """Sign in with email, password and authenticator or recovery code."""

    workspace_id = guest_link_app(app)
    address = client_address(request)
    await count_password_attempt(address, body.email)
    outcome = await asyncio.to_thread(
        password_sign_in, app.scope.tenant_id, workspace_id, body, address
    )
    if outcome.failure == "code_required":
        raise HTTPException(status_code=401, detail=CODE_REQUIRED, headers=NO_STORE_HEADERS)
    if outcome.issued is None:
        raise HTTPException(status_code=401, detail=SIGN_IN_FAILED, headers=NO_STORE_HEADERS)
    issued = GuestSessionIssued(
        session=outcome.issued.credential,
        expires_at=outcome.issued.expires_at,
        renewable_until=outcome.issued.renewable_until,
    )
    return JSONResponse(issued.model_dump(mode="json"), headers=NO_STORE_HEADERS)


@router.post(
    "/{token}/guest/continue",
    status_code=202,
    response_model=ContinueAccepted,
    operation_id="public_app_guest_continue",
)
async def continue_with_email(
    body: ContinueRequest,
    request: Request,
    background: BackgroundTasks,
    app: PublicAppRequest = Depends(public_app_entry),
) -> JSONResponse:
    """The card's email step: always 202; a guest without a password gets a link."""

    workspace_id = guest_link_app(app)
    await count_password_attempt(client_address(request), body.email)
    address = normalized_email(body.email)
    if address is not None:
        # After the answer, so its timing says nothing about the address.
        background.add_task(deliver_guest_link, app, workspace_id, address, unless_password=True)
    response = JSONResponse(
        ContinueAccepted().model_dump(), status_code=202, headers=NO_STORE_HEADERS
    )
    response.background = background
    return response


def _signed_in(session: Session, app: PublicAppRequest) -> tuple[Guest, GuestSession]:
    """The guest behind this request's own Lodge-issued session."""

    viewer = app.viewer
    if viewer is None or viewer.guest_id is None or viewer.session_id is None:
        raise public_not_found()
    row = session.get(GuestSession, viewer.session_id)
    guest = session.get(Guest, viewer.guest_id)
    if row is None or guest is None or row.guest_id != guest.id or guest.status != "active":
        raise public_not_found()
    return guest, row


def _status(app: PublicAppRequest) -> CredentialStatus:
    with get_session() as session, tenant_scope(app.scope.tenant_id):
        guest, row = _signed_in(session, app)
        state = passwords.credential_state(session, guest_id=guest.id, signed_in=row)
    return CredentialStatus(password_set=state.password_set, can_reset=state.can_reset)


@router.get(
    "/{token}/guest/credentials",
    response_model=CredentialStatus,
    operation_id="public_app_guest_credentials",
)
async def credential_status(app: PublicAppRequest = Depends(admitted_public_app)) -> JSONResponse:
    """Whether the signed-in guest has a password, and whether they may reset it."""

    guest_link_app(app)
    status = await asyncio.to_thread(_status, app)
    return JSONResponse(status.model_dump(), headers=NO_STORE_HEADERS)


def _start(app: PublicAppRequest, body: CredentialChangeRequest) -> CredentialChangeStarted:
    with get_session() as session, tenant_scope(app.scope.tenant_id):
        guest, row = _signed_in(session, app)
        try:
            started = passwords.start_enrollment(
                session,
                guest=guest,
                signed_in=row,
                password=body.password,
                current_password=body.current_password,
                issuer=app.scope.app_name or "Lodge",
            )
        except passwords.PasswordRejected as exc:
            session.rollback()
            raise _refused(422, "password_rejected", str(exc)) from None
        except passwords.ChangeRefused as exc:
            session.rollback()
            if exc.code == "current_password_wrong":
                _audit(
                    session, "password_change_failed", guest.id, outcome="failure", reason=exc.code
                )
                session.commit()
            raise _refused(403, exc.code, exc.message) from None
        session.commit()
    return CredentialChangeStarted.model_validate(started)


def _viewer_email(app: PublicAppRequest) -> str:
    viewer = app.viewer
    if viewer is None or viewer.guest_id is None:
        raise public_not_found()
    return viewer.email or str(viewer.guest_id)


@router.post(
    "/{token}/guest/credentials",
    response_model=CredentialChangeStarted,
    operation_id="public_app_guest_credentials_change",
)
async def change_credentials(
    body: CredentialChangeRequest,
    request: Request,
    app: PublicAppRequest = Depends(admitted_public_app),
) -> JSONResponse:
    """Stage a new password; confirm it with an authenticator code."""

    guest_link_app(app)
    await count_password_attempt(client_address(request), _viewer_email(app))
    started = await asyncio.to_thread(_start, app, body)
    return JSONResponse(started.model_dump(mode="json"), headers=NO_STORE_HEADERS)


_EVENT_FOR_KIND = {"set": "password_set", "changed": "password_changed", "reset": "password_reset"}


def _confirm(app: PublicAppRequest, code: str) -> CredentialChanged:
    with get_session() as session, tenant_scope(app.scope.tenant_id):
        guest, row = _signed_in(session, app)
        try:
            kind, ended = passwords.finish_enrollment(
                session, guest=guest, signed_in=row, code=code
            )
        except passwords.ConfirmationFailed:
            session.rollback()
            raise _refused(
                422,
                "code_rejected",
                "That code does not match. Check the time on your device, or start again.",
            ) from None
        _audit(session, _EVENT_FOR_KIND[kind], guest.id, sessions_ended=ended)
        session.commit()
    return CredentialChanged(kind=kind, sessions_ended=ended)


@router.post(
    "/{token}/guest/credentials/confirm",
    response_model=CredentialChanged,
    operation_id="public_app_guest_credentials_confirm",
)
async def confirm_credentials(
    body: CredentialConfirmRequest,
    request: Request,
    app: PublicAppRequest = Depends(admitted_public_app),
) -> JSONResponse:
    """Make the staged password live; the guest's other sessions end."""

    guest_link_app(app)
    await count_password_attempt(client_address(request), _viewer_email(app))
    changed = await asyncio.to_thread(_confirm, app, body.code)
    return JSONResponse(changed.model_dump(), headers=NO_STORE_HEADERS)


__all__ = ["router"]
