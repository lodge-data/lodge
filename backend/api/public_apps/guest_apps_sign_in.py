"""Signing a guest in on their organization's Apps page.

A guest's Apps page (``/apps?org=<slug>``) signs them in the way an app's own
page does, then lists their apps. Each sign-in lands on one app the guest was
granted, their oldest (``app_directory.sign_in_app``): the session it opens is
that app's, and the page opens the others from it.

* ``GET  /public-apps/guest-apps/{org}`` names the organization and whether
  its guests may sign in with Google.
* ``POST /public-apps/guest-apps/{org}/continue`` is the email step. It answers
  the same 202 for every address and, after answering, emails a link to the
  Apps page to an invited guest with a granted app and no password.
* ``POST /public-apps/guest-apps/{org}/sign-in-link`` emails that link whether
  or not the guest has a password ("Forgot password?").
* ``POST /public-apps/guest-apps/{org}/password-session`` signs in with email,
  password and code, and answers the session with the link of the app it is for.

An unknown organization, and an organization asked for on another
organization's custom domain, are the same 404. Password attempts are limited
as on an app's page, and nothing here says whether an address is a guest.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from dataclasses import dataclass

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from backend.api.client_address import client_address
from backend.api.public_apps.app_directory import SignInApp, sign_in_app
from backend.api.public_apps.guest_password_routes import (
    CODE_REQUIRED,
    SIGN_IN_FAILED,
    ContinueAccepted,
    ContinueRequest,
    PasswordSessionRequest,
    count_password_attempt,
    password_sign_in,
)
from backend.api.public_apps.guest_routes import SignInLinkRequest
from backend.api.public_apps.scope import NO_STORE_HEADERS, public_not_found
from backend.core.db.session import get_session
from backend.core.enterprise_hooks import resolve_request_host_tenant_async
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.access.guests import Guest
from backend.modules.communications.email_sender import EmailDeliveryError
from backend.modules.guests.app_grants import AppNotGranted
from backend.modules.guests.delivery import DeliveryUnavailable, deliver_sign_in_link
from backend.modules.guests.google import google_sign_in_available
from backend.modules.guests.identity import invited_guest, normalized_email
from backend.modules.guests.password_sign_in import decoy_password_check
from backend.modules.guests.passwords import password_is_set
from backend.modules.guests.sessions import SignInLinkRateLimited
from backend.modules.tenants.service import get_tenant_by_slug

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/public-apps/guest-apps", tags=["public-apps"])


@dataclass(frozen=True)
class Organization:
    tenant_id: uuid.UUID
    slug: str
    name: str


class OrganizationRead(BaseModel):
    name: str
    google_sign_in: bool


class AppsPageSession(BaseModel):
    session: str
    expires_at: str
    renewable_until: str
    #: The hosted link of the app the session is for.
    link: str


def _organization(slug: str) -> Organization | None:
    with get_session() as session:
        tenant = get_tenant_by_slug(session, slug)
        if tenant is None or tenant.status != "active":
            return None
        return Organization(
            tenant_id=tenant.id, slug=tenant.slug, name=tenant.display_name or tenant.name
        )


async def organization_for(request: Request, slug: str) -> Organization:
    """The organization ``slug`` names, when it may be signed in to on this host."""

    if len(slug) > 64:
        raise public_not_found()
    organization = await asyncio.to_thread(_organization, slug)
    if organization is None:
        raise public_not_found()
    host_tenant = await resolve_request_host_tenant_async(request)
    if host_tenant is not None and host_tenant.tenant_id != organization.tenant_id:
        raise public_not_found()
    return organization


def guest_sign_in(
    tenant_id: uuid.UUID, email: str, *, unless_password: bool = False
) -> tuple[uuid.UUID, SignInApp] | None:
    """The invited guest at ``email`` and the app their Apps page sign-in lands on.

    ``None`` for an address that is not an invited, unsuspended guest of the
    tenant, for a guest with no live granted app, and, with ``unless_password``,
    for a guest who signs in with a password instead.
    """

    address = normalized_email(email)
    if address is None:
        return None
    with get_session() as session, tenant_scope(tenant_id):
        guest = invited_guest(session, tenant_id=tenant_id, email=address)
        if guest is None or (unless_password and password_is_set(session, guest.id)):
            return None
        guest_id = guest.id
    app = sign_in_app(tenant_id=tenant_id, guest_id=guest_id)
    return (guest_id, app) if app is not None else None


def deliver_apps_page_link(
    organization: Organization, address: str, *, unless_password: bool
) -> None:
    """Email the invited guest at ``address`` a link to their Apps page, if they have an app.

    Runs after the answer; nothing here may reach the requester.
    """

    try:
        found = guest_sign_in(organization.tenant_id, address, unless_password=unless_password)
        if found is None:
            return
        guest_id, app = found
        with get_session() as session, tenant_scope(organization.tenant_id):
            guest = session.get(Guest, guest_id)
            if guest is None:
                return
            deliver_sign_in_link(
                session,
                guest=guest,
                app_workspace_id=app.app_workspace_id,
                publication_token=app.link,
                app_name=organization.name,
                tenant_id=organization.tenant_id,
                requested_by="guest",
                apps_page_of=organization.slug,
            )
            session.commit()
    except (AppNotGranted, SignInLinkRateLimited) as exc:
        logger.info("apps page sign-in link not sent: %s", type(exc).__name__)
    except DeliveryUnavailable as exc:
        logger.warning("apps page sign-in link not sent: %s", exc)
    except EmailDeliveryError:
        logger.exception("apps page sign-in link email failed")
    except Exception:
        logger.exception("apps page sign-in link delivery failed")


def _accepted(background: BackgroundTasks) -> JSONResponse:
    response = JSONResponse(
        ContinueAccepted().model_dump(), status_code=202, headers=NO_STORE_HEADERS
    )
    response.background = background
    return response


@router.get(
    "/{org}", response_model=OrganizationRead, operation_id="public_guest_apps_organization"
)
async def read_organization(request: Request, org: str) -> JSONResponse:
    """The organization's name, and whether its guests may sign in with Google."""

    organization = await organization_for(request, org)
    google = await asyncio.to_thread(google_sign_in_available, organization.tenant_id)
    body = OrganizationRead(name=organization.name, google_sign_in=google)
    return JSONResponse(body.model_dump(), headers=NO_STORE_HEADERS)


@router.post(
    "/{org}/continue",
    status_code=202,
    response_model=ContinueAccepted,
    operation_id="public_guest_apps_continue",
)
async def continue_with_email(
    request: Request, org: str, body: ContinueRequest, background: BackgroundTasks
) -> JSONResponse:
    """The email step: always 202; a guest without a password gets a link."""

    organization = await organization_for(request, org)
    await count_password_attempt(client_address(request), body.email)
    address = normalized_email(body.email)
    if address is not None:
        background.add_task(deliver_apps_page_link, organization, address, unless_password=True)
    return _accepted(background)


@router.post(
    "/{org}/sign-in-link",
    status_code=202,
    response_model=ContinueAccepted,
    operation_id="public_guest_apps_sign_in_link",
)
async def request_sign_in_link(
    request: Request, org: str, body: SignInLinkRequest, background: BackgroundTasks
) -> JSONResponse:
    """Email a sign-in link to an invited guest. Always 202."""

    organization = await organization_for(request, org)
    address = normalized_email(body.email)
    if address is not None:
        background.add_task(deliver_apps_page_link, organization, address, unless_password=False)
    return _accepted(background)


@router.post(
    "/{org}/password-session",
    response_model=AppsPageSession,
    operation_id="public_guest_apps_password_session",
    responses={401: {"description": "The email, password and code do not match."}},
)
async def password_session(
    request: Request, org: str, body: PasswordSessionRequest
) -> JSONResponse:
    """Sign in with email, password and authenticator or recovery code."""

    organization = await organization_for(request, org)
    address = client_address(request)
    await count_password_attempt(address, body.email)
    found = await asyncio.to_thread(guest_sign_in, organization.tenant_id, body.email)
    if found is None:
        # No such guest, or no app to sign in to: the same answer, at the same
        # cost, as a wrong password.
        await asyncio.to_thread(decoy_password_check, body.password)
        raise HTTPException(status_code=401, detail=SIGN_IN_FAILED, headers=NO_STORE_HEADERS)
    outcome = await asyncio.to_thread(
        password_sign_in, organization.tenant_id, found[1].app_workspace_id, body, address
    )
    if outcome.failure == "code_required":
        raise HTTPException(status_code=401, detail=CODE_REQUIRED, headers=NO_STORE_HEADERS)
    if outcome.issued is None:
        raise HTTPException(status_code=401, detail=SIGN_IN_FAILED, headers=NO_STORE_HEADERS)
    issued = AppsPageSession(
        session=outcome.issued.credential,
        expires_at=outcome.issued.expires_at.isoformat(),
        renewable_until=outcome.issued.renewable_until.isoformat(),
        link=found[1].link,
    )
    return JSONResponse(issued.model_dump(), headers=NO_STORE_HEADERS)


__all__ = ["Organization", "organization_for", "router"]
