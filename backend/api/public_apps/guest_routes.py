"""Sign in and consent routes of a published app's guests.

* ``POST /public-apps/{link}/guest/sign-in-link`` asks for an emailed link. It
  answers 202 whether or not the address belongs to an invited guest, so it
  cannot be used to find out who is invited; delivery happens after the answer.
* ``POST /public-apps/{link}/guest/session`` exchanges the single-use link
  secret, emailed or issued after Google sign-in (``guest_google_routes``), for
  a session credential valid for this app only.
* ``POST /public-apps/{link}/guest/sign-out`` ends that session.
* ``POST /public-apps/{link}/guardian/consents`` and
  ``.../guardian/consents/{minor}/revoke`` let a signed-in guardian consent
  for, or withdraw consent for, a minor they are a guardian of.

Lodge-issued sign-in exists for hosted apps whose access mode is
``guest_link``. Any other app answers the same 404 as an unknown link.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import datetime

from fastapi import APIRouter, BackgroundTasks, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlmodel import col, select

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
from backend.models.access.guests import Guest
from backend.modules.communications.email_sender import EmailDeliveryError
from backend.modules.guests import consent as consents
from backend.modules.guests.app_grants import AppNotGranted
from backend.modules.guests.delivery import DeliveryUnavailable, deliver_sign_in_link
from backend.modules.guests.grant_wait import wait_for_guest_grants
from backend.modules.guests.identity import invited_guest, normalized_email
from backend.modules.guests.passwords import password_is_set
from backend.modules.guests.sessions import (
    SESSION_PREFIX,
    SignInLinkInvalid,
    SignInLinkRateLimited,
    redeem_sign_in_link,
    sign_out,
)
from backend.modules.public_apps.access import ACCESS_GUEST_LINK
from backend.modules.public_apps.end_user_auth import bearer_token

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/public-apps", tags=["public-apps"])


class SignInLinkRequest(BaseModel):
    email: str = Field(max_length=320)


class SignInLinkAccepted(BaseModel):
    status: str = "accepted"


class GuestSessionRequest(BaseModel):
    link: str = Field(max_length=128)


class GuestSessionIssued(BaseModel):
    session: str
    #: When the session ends unless used; each use moves it later.
    expires_at: datetime
    #: When the session ends however much it is used.
    renewable_until: datetime


class ConsentRequest(BaseModel):
    minor_guest_id: uuid.UUID


def guest_link_app(app: PublicAppRequest) -> uuid.UUID:
    if app.scope.mode != ACCESS_GUEST_LINK or app.scope.app_workspace_id is None:
        raise public_not_found()
    return app.scope.app_workspace_id


def deliver_guest_link(
    app: PublicAppRequest,
    workspace_id: uuid.UUID,
    address: str,
    *,
    unless_password: bool = False,
) -> None:
    """Issue and email a link to the invited guest holding ``address``, if any.

    With ``unless_password`` a guest who has a password gets nothing: they
    sign in with it, and "Forgot password?" asks for a link outright.
    """

    scope = app.scope
    try:
        with get_session() as session, tenant_scope(scope.tenant_id):
            guest = invited_guest(session, tenant_id=scope.tenant_id, email=address)
            if guest is None or (unless_password and password_is_set(session, guest.id)):
                return
            deliver_sign_in_link(
                session,
                guest=guest,
                app_workspace_id=workspace_id,
                publication_token=app.token,
                app_name=scope.app_name,
                tenant_id=scope.tenant_id,
                requested_by="guest",
            )
            session.commit()
    except AppNotGranted:
        logger.info("guest sign-in link not sent: app not granted to this guest")
    except SignInLinkRateLimited:
        logger.info("guest sign-in link rate limited")
    except DeliveryUnavailable as exc:
        logger.warning("guest sign-in link not sent: %s", exc)
    except EmailDeliveryError:
        logger.exception("guest sign-in link email failed")
    except Exception:
        # Delivery runs after the answer; nothing here may reach the requester.
        logger.exception("guest sign-in link delivery failed")


@router.post(
    "/{token}/guest/sign-in-link",
    status_code=202,
    response_model=SignInLinkAccepted,
    operation_id="public_app_guest_request_sign_in_link",
)
def request_sign_in_link(
    body: SignInLinkRequest,
    background: BackgroundTasks,
    app: PublicAppRequest = Depends(public_app_entry),
) -> JSONResponse:
    """Email a sign-in link to an invited guest. Always 202."""

    workspace_id = guest_link_app(app)
    address = normalized_email(body.email)
    if address is not None:
        background.add_task(deliver_guest_link, app, workspace_id, address)
    response = JSONResponse(
        SignInLinkAccepted().model_dump(), status_code=202, headers=NO_STORE_HEADERS
    )
    response.background = background
    return response


def _redeem(app: PublicAppRequest, workspace_id: uuid.UUID, link: str) -> GuestSessionIssued:
    with get_session() as session, tenant_scope(app.scope.tenant_id):
        try:
            issued = redeem_sign_in_link(session, secret=link, app_workspace_id=workspace_id)
        except SignInLinkInvalid:
            session.rollback()
            raise public_not_found() from None
        # The commit expires the guest row, so its id is read while it is loaded.
        guest_id = issued.guest.id
        record_event(
            session=session,
            event_type="guest.signed_in",
            target_type="guest",
            target_id=str(guest_id),
            details={
                "method": "sign_in_link",
                "verified_by": issued.method,
                "app_workspace_id": str(workspace_id),
            },
        )
        session.commit()
    wait_for_guest_grants(app.scope.tenant_id, guest_id)
    return GuestSessionIssued(
        session=issued.credential,
        expires_at=issued.expires_at,
        renewable_until=issued.renewable_until,
    )


@router.post(
    "/{token}/guest/session",
    response_model=GuestSessionIssued,
    operation_id="public_app_guest_session",
)
async def redeem_link(
    body: GuestSessionRequest, app: PublicAppRequest = Depends(public_app_entry)
) -> JSONResponse:
    """Exchange a single-use sign-in link for a session. Unusable links are a 404."""

    workspace_id = guest_link_app(app)
    issued = await asyncio.to_thread(_redeem, app, workspace_id, body.link)
    return JSONResponse(issued.model_dump(mode="json"), headers=NO_STORE_HEADERS)


def _sign_out(app: PublicAppRequest, credential: str) -> None:
    with get_session() as session, tenant_scope(app.scope.tenant_id):
        sign_out(session, credential=credential)
        session.commit()


@router.post("/{token}/guest/sign-out", status_code=204, operation_id="public_app_guest_sign_out")
async def sign_out_guest(
    request: Request, app: PublicAppRequest = Depends(admitted_public_app)
) -> JSONResponse:
    """End the caller's session credential."""

    credential = bearer_token(request.headers.get("authorization"))
    if credential and credential.startswith(SESSION_PREFIX):
        await asyncio.to_thread(_sign_out, app, credential)
    return JSONResponse(None, status_code=204, headers=NO_STORE_HEADERS)


def _guardian_change(app: PublicAppRequest, minor_id: uuid.UUID, *, grant: bool) -> None:
    viewer = app.viewer
    if viewer is None:
        raise public_not_found()
    with get_session() as session, tenant_scope(app.scope.tenant_id):
        guardian = session.get(Guest, viewer.guest_id)
        try:
            if guardian is None or guardian.status != "active":
                raise consents.ConsentError("Only a guardian of this person can change consent.")
            if grant:
                consents.record_guardian_consent(session, guardian=guardian, minor_id=minor_id)
            else:
                active = session.exec(
                    select(consents.GuestConsent).where(
                        col(consents.GuestConsent.guest_id) == minor_id,
                        col(consents.GuestConsent.revoked_at).is_(None),
                    )
                ).all()
                if not active:
                    raise consents.ConsentError("There is no active consent to withdraw.")
                for item in active:
                    consents.revoke_consent(session, consent_id=item.id, by_guest=guardian.id)
        except consents.ConsentError as exc:
            session.rollback()
            from fastapi import HTTPException

            raise HTTPException(
                status_code=403,
                detail={"code": "consent_refused", "message": str(exc)},
                headers=NO_STORE_HEADERS,
            ) from exc
        record_event(
            session=session,
            event_type="guest.consent_recorded" if grant else "guest.consent_revoked",
            target_type="guest",
            target_id=str(minor_id),
            details={"by_guest_id": str(guardian.id)},
        )
        session.commit()


@router.post(
    "/{token}/guardian/consents", status_code=204, operation_id="public_app_guardian_consent"
)
async def give_consent(
    body: ConsentRequest, app: PublicAppRequest = Depends(admitted_public_app)
) -> JSONResponse:
    """The signed-in guardian consents for a minor they are a guardian of."""

    await asyncio.to_thread(_guardian_change, app, body.minor_guest_id, grant=True)
    return JSONResponse(None, status_code=204, headers=NO_STORE_HEADERS)


@router.post(
    "/{token}/guardian/consents/{minor_guest_id}/revoke",
    status_code=204,
    operation_id="public_app_guardian_consent_revoke",
)
async def withdraw_consent(
    minor_guest_id: uuid.UUID, app: PublicAppRequest = Depends(admitted_public_app)
) -> JSONResponse:
    """The signed-in guardian withdraws every active consent for their minor."""

    await asyncio.to_thread(_guardian_change, app, minor_guest_id, grant=False)
    return JSONResponse(None, status_code=204, headers=NO_STORE_HEADERS)


__all__ = ["router"]
