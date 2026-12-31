"""OAuth 2.1 endpoints: registration, authorization with consent, token, revocation.

``/register``, ``/token`` and ``/revoke`` are called by the client itself and
carry no Lodge session. ``/authorize`` is the browser entry point: it checks
the client and its redirect URI, then hands the person to the consent page.
The consent page reads ``/authorize/context`` and posts ``/authorize/decision``
with the person's Lodge session; API keys are refused there, so an agent can
never approve its own access.
"""

from __future__ import annotations

import asyncio
import html
import json
import uuid
from typing import Any
from urllib.parse import urlencode, urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from pydantic import BaseModel, Field
from sqlmodel import col, select

from backend.api.auth import get_current_user
from backend.api.deps import get_session, parse_actor, verify_project_access, visible_project_ids
from backend.api.oauth.authorization_request import (
    RedirectableError,
    UnredirectableError,
    ordered_subset,
    sign_consent,
    validate_authorization_request,
    verify_consent,
)
from backend.api.oauth.clients import (
    authenticate_client,
    load_client,
    redirect_uri_registered,
    register_client,
    registration_response,
)
from backend.api.oauth.config import CONSENT_PAGE_PATH, issuer, scope_descriptions
from backend.api.oauth.errors import NO_STORE, OAuthError
from backend.api.oauth.grants import (
    IssuedTokens,
    create_grant,
    exchange_code,
    refresh,
    revoke_token,
)
from backend.api.oauth.rate_limit import admit_registration
from backend.core.auth.base import AuthUser
from backend.core.ontology.branch_scope import main_branch_scope_for_person_owned_row
from backend.models.projects.projects import Project
from backend.models.tenants.tenants import Tenant

router = APIRouter(prefix="/oauth", tags=["oauth"])

_MAX_REGISTRATION_BYTES = 16 * 1024


def _redirect_with(redirect_uri: str, params: dict[str, str | None]) -> str:
    """The client's redirect URI with ``params`` and the RFC 9207 ``iss`` appended."""

    params = {**params, "iss": issuer()}
    query = urlencode({key: value for key, value in params.items() if value is not None})
    separator = "&" if urlsplit(redirect_uri).query else ("" if redirect_uri.endswith("?") else "?")
    return f"{redirect_uri}{separator}{query}"


def _error_redirect(error: RedirectableError) -> str:
    return _redirect_with(
        error.redirect_uri,
        {
            "error": error.error,
            "error_description": error.description,
            "state": error.state,
        },
    )


def _error_page(message: str) -> HTMLResponse:
    body = (
        "<!doctype html><html><head><meta charset='utf-8'><title>Lodge</title></head>"
        "<body style='font-family:system-ui;max-width:32rem;margin:4rem auto;padding:0 1rem'>"
        "<h1 style='font-size:1.1rem'>This connection cannot continue</h1>"
        f"<p>{html.escape(message)}</p>"
        "</body></html>"
    )
    return HTMLResponse(body, status_code=400, headers=NO_STORE)


def _interactive(user: AuthUser) -> AuthUser:
    """Only a person signed in to Lodge may approve an app, never an API key."""

    if user.granted_scopes is not None or user.principal_kind != "user":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Apps can only be approved by a person signed in to Lodge.",
        )
    return user


def _single_params(items: list[tuple[str, Any]]) -> dict[str, str]:
    """Request parameters, refusing any repeated one (RFC 6749 section 3.1)."""

    params: dict[str, str] = {}
    for key, value in items:
        if key in params:
            raise OAuthError("invalid_request", f"Parameter {key} is repeated")
        if not isinstance(value, str):
            raise OAuthError("invalid_request", f"Parameter {key} must be text")
        params[key] = value
    return params


@router.post("/register", status_code=status.HTTP_201_CREATED)
async def register_oauth_client(request: Request) -> JSONResponse:
    if not await asyncio.to_thread(admit_registration, request):
        return JSONResponse(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            content={"error": "slow_down", "error_description": "Too many registrations"},
            headers={**NO_STORE, "Retry-After": "60"},
        )
    raw = await request.body()
    if len(raw) > _MAX_REGISTRATION_BYTES:
        return OAuthError("invalid_client_metadata", "The registration is too large").response()
    try:
        metadata = json.loads(raw)
    except ValueError:
        return OAuthError("invalid_client_metadata", "The body must be JSON").response()

    def store() -> dict[str, Any]:
        with get_session() as session:
            client, secret = register_client(session, metadata)
            body = registration_response(client, secret)
            session.commit()
        return body

    try:
        body = await run_in_threadpool(store)
    except OAuthError as exc:
        return exc.response()
    return JSONResponse(status_code=status.HTTP_201_CREATED, content=body, headers=NO_STORE)


@router.get("/authorize", include_in_schema=False)
def authorize(request: Request) -> Response:
    try:
        params = _single_params(list(request.query_params.multi_items()))
    except OAuthError as exc:
        return _error_page(exc.description)
    with get_session() as session:
        try:
            validate_authorization_request(session, params)
        except UnredirectableError as exc:
            return _error_page(str(exc))
        except RedirectableError as exc:
            return RedirectResponse(_error_redirect(exc), status_code=status.HTTP_302_FOUND)
    return RedirectResponse(
        f"{CONSENT_PAGE_PATH}?{request.url.query}", status_code=status.HTTP_302_FOUND
    )


class ConsentScope(BaseModel):
    name: str
    description: str


class ConsentProject(BaseModel):
    id: uuid.UUID
    name: str


class ConsentContext(BaseModel):
    client_name: str
    redirect_host: str
    account_email: str
    #: The person's organization, which a default (tenant-wide) approval
    #: covers. ``None`` when the person belongs to no tenant: they can only
    #: approve the app for one project.
    tenant_name: str | None = None
    scopes: list[ConsentScope]
    projects: list[ConsentProject]
    consent_token: str | None = None
    redirect_to: str | None = None


@router.get("/authorize/context", response_model=ConsentContext)
def authorize_context(
    request: Request, user: AuthUser = Depends(get_current_user)
) -> ConsentContext:
    _interactive(user)
    try:
        params = _single_params(list(request.query_params.multi_items()))
    except OAuthError as exc:
        raise HTTPException(status_code=400, detail=exc.description) from exc
    with get_session() as session:
        try:
            auth_request = validate_authorization_request(session, params)
        except UnredirectableError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except RedirectableError as exc:
            return ConsentContext(
                client_name="",
                redirect_host=urlsplit(exc.redirect_uri).netloc,
                account_email=user.email,
                scopes=[],
                projects=[],
                redirect_to=_error_redirect(exc),
            )
        tenant_name = _tenant_name(session, user)
        project_ids = visible_project_ids(session, user)
        rows = (
            session.exec(
                select(Project.id, Project.name)
                .where(col(Project.id).in_(project_ids))
                .order_by(col(Project.name))
            ).all()
            if project_ids
            else []
        )
    descriptions = scope_descriptions()
    return ConsentContext(
        client_name=auth_request.client_name,
        redirect_host=urlsplit(auth_request.redirect_uri).netloc
        or urlsplit(auth_request.redirect_uri).scheme,
        account_email=user.email,
        tenant_name=tenant_name,
        scopes=[ConsentScope(name=s, description=descriptions[s]) for s in auth_request.scopes],
        projects=[ConsentProject(id=row[0], name=row[1]) for row in rows],
        consent_token=sign_consent(auth_request, user_id=user.user_id, tenant_id=user.tenant_id),
    )


def _tenant_name(session: Any, user: AuthUser) -> str | None:
    """The organization the person is working in, which a tenant-wide approval covers."""

    if user.tenant_id is None:
        return None
    tenant = session.get(Tenant, user.tenant_id)
    if tenant is None or tenant.status != "active":
        return None
    return tenant.display_name or tenant.name


class ConsentDecision(BaseModel):
    consent_token: str = Field(min_length=1, max_length=16_384)
    approve: bool
    #: ``None`` approves the app across the person's projects in their tenant;
    #: a project id limits the connection to that one project.
    project_id: uuid.UUID | None = None
    scopes: list[str] | None = None


class ConsentOutcome(BaseModel):
    redirect_to: str


@router.post("/authorize/decision", response_model=ConsentOutcome)
def authorize_decision(
    body: ConsentDecision, user: AuthUser = Depends(get_current_user)
) -> ConsentOutcome:
    _interactive(user)
    actor = parse_actor(user)
    try:
        auth_request = verify_consent(
            body.consent_token, user_id=user.user_id, tenant_id=user.tenant_id
        )
    except (ValueError, KeyError, TypeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc) or "Invalid approval") from exc
    if not body.approve:
        declined = RedirectableError(
            "access_denied",
            "The person declined the request",
            auth_request.redirect_uri,
            auth_request.state,
        )
        return ConsentOutcome(redirect_to=_error_redirect(declined))
    chosen = auth_request.scopes if body.scopes is None else tuple(body.scopes)
    if not chosen or not set(chosen) <= set(auth_request.scopes):
        raise HTTPException(
            status_code=422, detail="Choose at least one of the permissions the app asked for."
        )
    scopes = ordered_subset(chosen, auth_request.scopes)
    # The approval is a person's own record; a branch checked out in the
    # browser must not scope it.
    with main_branch_scope_for_person_owned_row(), get_session() as session:
        if body.project_id is not None:
            verify_project_access(session, body.project_id, user, capability="project.read")
        elif _tenant_name(session, user) is None:
            raise HTTPException(
                status_code=422,
                detail=(
                    "Your Lodge account does not belong to an organization, "
                    "so choose one project for this app."
                ),
            )
        client = load_client(session, auth_request.client_id)
        if client is None or not redirect_uri_registered(
            auth_request.redirect_uri, client.redirect_uris
        ):
            raise HTTPException(status_code=400, detail="This app is no longer registered.")
        code = create_grant(
            session,
            request=auth_request,
            client=client,
            user_id=actor,
            tenant_id=user.tenant_id,
            project_id=body.project_id,
            scopes=scopes,
        )
        session.commit()
    return ConsentOutcome(
        redirect_to=_redirect_with(
            auth_request.redirect_uri,
            {"code": code, "state": auth_request.state},
        )
    )


@router.post("/token")
async def issue_token(request: Request) -> JSONResponse:
    try:
        form = _single_params(list((await request.form()).multi_items()))
    except OAuthError as exc:
        return exc.response()
    authorization = request.headers.get("authorization")

    def grant() -> IssuedTokens:
        with main_branch_scope_for_person_owned_row(), get_session() as session:
            client = authenticate_client(session, form, authorization)
            grant_type = form.get("grant_type")
            if grant_type == "authorization_code":
                tokens = exchange_code(
                    session,
                    client,
                    code=form.get("code"),
                    redirect_uri=form.get("redirect_uri"),
                    code_verifier=form.get("code_verifier"),
                    resource=form.get("resource"),
                )
            elif grant_type == "refresh_token":
                tokens = refresh(
                    session,
                    client,
                    refresh_token=form.get("refresh_token"),
                    scope=form.get("scope"),
                    resource=form.get("resource"),
                )
            else:
                raise OAuthError(
                    "unsupported_grant_type",
                    "grant_type must be authorization_code or refresh_token",
                )
            session.commit()
        return tokens

    try:
        tokens = await run_in_threadpool(grant)
    except OAuthError as exc:
        return exc.response()
    return JSONResponse(tokens.body(), headers=NO_STORE)


@router.post("/revoke")
async def revoke(request: Request) -> Response:
    try:
        form = _single_params(list((await request.form()).multi_items()))
    except OAuthError as exc:
        return exc.response()
    authorization = request.headers.get("authorization")

    def revoke_grant_of_token() -> None:
        with main_branch_scope_for_person_owned_row(), get_session() as session:
            client = authenticate_client(session, form, authorization)
            revoke_token(session, client, form.get("token"))
            session.commit()

    try:
        await run_in_threadpool(revoke_grant_of_token)
    except OAuthError as exc:
        return exc.response()
    return Response(status_code=status.HTTP_200_OK, headers=NO_STORE)


__all__ = ["router"]
