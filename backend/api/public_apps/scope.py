"""Resolve, authenticate and admit one public-app request.

Every public route depends on :func:`admitted_public_app`: the link must open a
live publication (any failure is the same 404), a publication open only to the
app's signed-in users must be shown a valid end-user token (any failure is the
same 401, decided only after the link resolved, so a token probe cannot reveal
a link), and the request must be admitted in the publication's own lane before
any work starts. The read
handlers then run inside :meth:`PublicAppRequest.read_scope`: the
publication's tenant and the viewer's principal (so row security polices the
reads), Main, and public disclosure (so every record and field admission also
requires the ``embed`` operation).
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import re
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from functools import partial
from typing import Any

from fastapi import Depends, HTTPException, Path, Query, Request

from backend.api.deps import get_session
from backend.api.public_apps.audit import PUBLIC_APP_END_USER_TOKENS, record_refused_link
from backend.api.public_apps.sign_in_page import sign_in_page_details
from backend.config import settings
from backend.core.auth.base import AuthUser
from backend.core.auth.request_identity import verified_http_caller_scope
from backend.core.auth.viewer_principal import (
    anonymous_reader_principal,
    guest_principal,
    user_viewer_principal,
)
from backend.core.db.statement_budget import statement_budget
from backend.core.enterprise_hooks import request_host
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.resource_metering import admit_public_request
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.middleware.view_as_context import ViewAs, view_as_scope
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.modules.guests.authenticate import CredentialRejected, authenticate_viewer
from backend.modules.guests.viewer import AppViewer, ViewerRefused
from backend.modules.permissions.disclosure import public_disclosure
from backend.modules.permissions.view_as.guard import admit as admit_view
from backend.modules.permissions.view_as.guard import open_session as open_view_session
from backend.modules.permissions.view_as.principals import ViewedPrincipal
from backend.modules.permissions.view_as.sessions import HEADER as VIEW_AS_HEADER
from backend.modules.public_apps import (
    PublicAppScope,
    PublicAppUnavailable,
    resolve_publication,
)
from backend.modules.public_apps.access import ACCESS_LINK
from backend.modules.public_apps.availability import workspace_is_visible
from backend.modules.public_apps.external_apps import (
    EXTERNAL_APP_ID_PREFIX,
    resolve_external_app,
)
from backend.modules.public_apps.media_scope import bind_public_app_request

logger = logging.getLogger(__name__)

#: Sent by the public host so visitors behind one address are admitted fairly.
VISITOR_HEADER = "X-Lodge-Visitor"
_VISITOR_SHAPE = re.compile(r"^[A-Za-z0-9_-]{16,64}$")
NOT_FOUND = "Not found"
#: The placeholder project an embedded pane sends; it names the publication's own.
NO_PROJECT_ID = "00000000-0000-0000-0000-000000000000"
#: CORS headers are not here: ``cors.PublicAppCorsMiddleware`` owns them.
PUBLIC_HEADERS = {"X-Content-Type-Options": "nosniff"}
APP_PATH_DESCRIPTION = (
    "The external app's public app id (lapp_...), or a hosted app's link token (exapp_...)."
)
#: The ``WWW-Authenticate`` realm of signed-in publications.
SIGN_IN_REALM = "lodge-public-app"
#: Headers of a public response that no cache may keep (errors, refusals).
NO_STORE_HEADERS = {**PUBLIC_HEADERS, "Cache-Control": "no-store"}
#: Headers of a response that answers one viewer: no shared cache may keep it.
VIEWER_PRIVATE_HEADERS = {
    **PUBLIC_HEADERS,
    "Cache-Control": "private, no-store",
    "Vary": "Authorization",
}


#: A public read cut off by its database budget may be retried after this long.
BUDGET_RETRY_AFTER_SECONDS = 5


def public_budget_exceeded() -> HTTPException:
    """The retryable refusal of a public read that outran its database budget."""
    return HTTPException(
        status_code=503,
        detail={
            "code": "public_read_budget_exceeded",
            "message": "This read took longer than a public app allows. Narrow it and retry.",
            "retry_after_seconds": BUDGET_RETRY_AFTER_SECONDS,
        },
        headers={**NO_STORE_HEADERS, "Retry-After": str(BUDGET_RETRY_AFTER_SECONDS)},
    )


def public_not_found() -> HTTPException:
    """The one response every unusable link gets."""
    return HTTPException(
        status_code=404,
        detail=NOT_FOUND,
        headers=NO_STORE_HEADERS,
    )


def sign_in_required(scope: PublicAppScope, *, presented: bool) -> HTTPException:
    """The one refusal of a sign-in publication's request without a valid credential.

    The body tells the hosted page and SDKs how users sign in. It is the same
    for a missing, expired, forged or otherwise invalid credential; only
    ``WWW-Authenticate`` adds ``error="invalid_token"`` once one was presented
    (RFC 6750 section 3.1). An app whose users Lodge signs in (guests, or members
    of its organization) adds what its sign-in page shows, and every hosted app
    adds its badge: see ``sign_in_page.sign_in_page_details``. Reads the
    database: call it off the event loop.
    """

    challenge = f'Bearer realm="{SIGN_IN_REALM}"'
    if presented:
        challenge += ', error="invalid_token"'
    policy = scope.sign_in
    detail: dict[str, Any] = {
        "code": "sign_in_required",
        "message": "Sign in to use this app.",
        "sign_in_url": policy.sign_in_url if policy is not None else None,
        "embed_origins": list(policy.embed_origins) if policy is not None else [],
    }
    detail.update(sign_in_page_details(scope))
    return HTTPException(
        status_code=401,
        detail=detail,
        headers={**NO_STORE_HEADERS, "WWW-Authenticate": challenge, "Vary": "Authorization"},
    )


def viewer_refused(exc: ViewerRefused) -> HTTPException:
    """A verified guest who may not read. The reason is shown to the person."""

    return HTTPException(
        status_code=403,
        detail={"code": exc.code, "message": exc.message},
        headers={**NO_STORE_HEADERS, "Vary": "Authorization"},
    )


class _SignInRequired(Exception):
    def __init__(self, scope: PublicAppScope, *, presented: bool) -> None:
        super().__init__("sign in required")
        self.scope = scope
        self.presented = presented


def authenticate_end_user(
    scope: PublicAppScope, authorization: str | None, *, host: str | None = None
) -> AppViewer | None:
    """The guest or member this request is; ``None`` for anyone-with-the-link.

    Runs on a worker thread: a key set may have to be fetched.
    """

    try:
        viewer = authenticate_viewer(scope, authorization, host=host)
    except CredentialRejected as exc:
        PUBLIC_APP_END_USER_TOKENS.labels("refused" if exc.presented else "missing").inc()
        raise _SignInRequired(scope, presented=exc.presented) from exc
    if viewer is not None:
        PUBLIC_APP_END_USER_TOKENS.labels("verified").inc()
    return viewer


@dataclass(frozen=True)
class ViewingApp:
    """An administrator's view-as session reading this app as its subject."""

    view: ViewAs
    viewed: ViewedPrincipal


@dataclass(frozen=True)
class PublicAppRequest:
    """One admitted request, the publication it reads, and the guest reading it, if any."""

    scope: PublicAppScope
    token: str
    #: The verified guest of a sign-in publication; ``None`` for an
    #: link app unless it presents an optional exchanged Lodge-user credential.
    viewer: AppViewer | None = None
    #: An administrator viewing the app as someone, read only.
    viewing: ViewingApp | None = None

    @property
    def is_personalized(self) -> bool:
        """Whether this request uses a verified person's or guest's identity."""
        return self.viewer is not None or self.viewing is not None

    @property
    def requires_sign_in(self) -> bool:
        return self.scope.mode != ACCESS_LINK or self.is_personalized

    @property
    def principal(self) -> AuthUser:
        """Who the read handlers run as: the guest itself, never a shared principal."""
        if self.viewing is not None:
            return self.viewing.viewed.user
        if self.viewer is not None and self.viewer.user_id is not None:
            return user_viewer_principal(
                user_id=self.viewer.user_id,
                project_id=self.scope.project_id,
                tenant_id=self.scope.tenant_id,
                display_name=self.viewer.display_name,
                publication_id=self.scope.source_publication_id,
                source_project_ids=self.scope.source_project_ids,
            )
        if self.viewer is not None and self.viewer.guest_id is not None:
            return guest_principal(
                guest_id=self.viewer.guest_id,
                project_id=self.scope.project_id,
                tenant_id=self.scope.tenant_id,
                display_name=self.viewer.display_name,
                publication_id=self.scope.source_publication_id,
                source_project_ids=self.scope.source_project_ids,
            )
        return anonymous_reader_principal(
            publication_id=self.scope.publication_id,
            project_id=self.scope.project_id,
            tenant_id=self.scope.tenant_id,
            display_name=self.scope.display_name,
            source_project_ids=self.scope.source_project_ids,
        )

    @contextmanager
    def read_scope(self) -> Iterator[None]:
        principal = self.principal
        database = (
            self.viewing.viewed.database
            if self.viewing is not None
            else AccessPrincipal(
                principal.principal_kind,
                principal.user_id,
                viewer_project_id=self.scope.project_id,
                viewer_publication_id=self.scope.source_publication_id,
            )
        )
        with (
            bind_public_app_request(self),
            verified_http_caller_scope(None),
            tenant_scope(self.scope.tenant_id),
            principal_scope(database),
            view_as_scope(self.viewing.view if self.viewing is not None else None),
            selected_branch_scope(None),
            public_disclosure(self.scope.source_project_ids),
            statement_budget(
                statement_ms=settings.public_app_statement_timeout_ms,
                total_seconds=settings.public_app_request_budget_seconds,
            ),
        ):
            yield


def resolve_scope(token: str) -> PublicAppScope:
    """Resolve a hosted link or an external app id in a session of its own.

    The lookup runs before any tenant is known.
    """

    with get_session() as session:
        if token.startswith(EXTERNAL_APP_ID_PREFIX):
            return resolve_external_app(session, token)
        return resolve_publication(session, token)


def _resolve_and_authenticate(
    token: str,
    authorization: str | None,
    *,
    authenticate: bool = True,
    host: str | None = None,
) -> tuple[PublicAppScope, AppViewer | None]:
    # The link first: an unusable link is a 404 whatever token comes with it.
    scope = resolve_scope(token)
    viewer = authenticate_end_user(scope, authorization, host=host) if authenticate else None
    if authenticate:
        app = PublicAppRequest(scope=scope, token=token, viewer=viewer)
        with app.read_scope(), get_session() as session:
            if not workspace_is_visible(session, scope):
                raise PublicAppUnavailable("app is not available to this viewer")
    return scope, viewer


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()[:24]


def admission_scopes(
    scope: PublicAppScope, request: Request, viewer: AppViewer | None = None
) -> list[tuple[str, int]]:
    """The publication's lane, the visitor's share of it, and the address's share.

    A signed-in visitor is the verified user (by the hash of their subject), so
    one user cannot take more than a visitor's share by rotating the anonymous
    visitor id.
    """

    address = request.client.host if request.client else "unknown"
    raw_visitor = request.headers.get(VISITOR_HEADER, "")
    if viewer is not None:
        visitor = f"subject:{viewer.subject_hash}"
    elif _VISITOR_SHAPE.fullmatch(raw_visitor):
        visitor = raw_visitor
    else:
        visitor = f"address:{address}"
    publication = scope.publication_id
    return [
        (f"pub:{publication}", settings.public_app_max_concurrent_requests),
        (f"pubv:{publication}:{_digest(visitor)}", settings.public_app_max_concurrent_per_visitor),
        (f"pubip:{publication}:{_digest(address)}", settings.public_app_max_concurrent_per_address),
    ]


#: More query values than any read the SDK makes; refused before any work.
MAX_QUERY_VALUES = 64


async def _resolve_and_admit(
    request: Request, token: str, *, audit: bool, authenticate: bool = True
) -> PublicAppRequest:
    if len(request.query_params.multi_items()) > MAX_QUERY_VALUES:
        raise HTTPException(
            status_code=422, detail="Too many query values.", headers=NO_STORE_HEADERS
        )
    view_token = request.headers.get(VIEW_AS_HEADER)
    if view_token and authenticate:
        return await _view_as_app(request, token, view_token)
    try:
        scope, viewer = await asyncio.to_thread(
            partial(
                _resolve_and_authenticate,
                token,
                request.headers.get("authorization"),
                authenticate=authenticate,
                host=request_host(request),
            )
        )
    except PublicAppUnavailable as exc:
        logger.info("public app link refused: %s", exc)
        if audit:
            await asyncio.to_thread(record_refused_link, token, str(exc), request)
        raise public_not_found() from exc
    except _SignInRequired as exc:
        raise await asyncio.to_thread(sign_in_required, exc.scope, presented=exc.presented) from exc
    except ViewerRefused as exc:
        raise viewer_refused(exc) from exc
    await admit_public_request(
        request,
        tenant_id=scope.tenant_id,
        scopes=admission_scopes(scope, request, viewer),
    )
    return PublicAppRequest(scope=scope, token=token, viewer=viewer)


def _open_app_view(token: str, view_token: str, request: Request) -> PublicAppRequest:
    """Resolve the link and the view-as session reading it, then audit the request.

    The secret alone stands for the administrator here: it was handed to their
    browser once. It opens only the publication its session names.
    """
    scope = resolve_scope(token)
    with tenant_scope(scope.tenant_id):
        row, viewed = open_view_session(view_token, None, request)
        if row.publication_id != scope.publication_id:
            raise HTTPException(
                status_code=403,
                detail={
                    "code": "view_as_unavailable",
                    "message": "This view-as session is for another app.",
                },
                headers=NO_STORE_HEADERS,
            )
        view = admit_view(request, row)
    app = PublicAppRequest(scope=scope, token=token, viewing=ViewingApp(view, viewed))
    with app.read_scope(), get_session() as session:
        if not workspace_is_visible(session, scope):
            raise PublicAppUnavailable("app is not available to this viewer")
    return app


async def _view_as_app(request: Request, token: str, view_token: str) -> PublicAppRequest:
    try:
        app = await asyncio.to_thread(_open_app_view, token, view_token, request)
    except PublicAppUnavailable as exc:
        logger.info("public app link refused while viewing as: %s", exc)
        raise public_not_found() from exc
    await admit_public_request(
        request,
        tenant_id=app.scope.tenant_id,
        scopes=admission_scopes(app.scope, request, None),
    )
    return app


async def admitted_public_app(
    request: Request, token: str = Path(description=APP_PATH_DESCRIPTION)
) -> PublicAppRequest:
    """The publication ``token`` opens, admitted in its own lane.

    The token is not length-validated by FastAPI: a malformed one gets the same
    404 as an unknown one, never a 422 that would describe the link format.
    """

    return await _resolve_and_admit(request, token, audit=False)


async def public_app_entry(
    request: Request, token: str = Path(description=APP_PATH_DESCRIPTION)
) -> PublicAppRequest:
    """The publication ``token`` opens, for the routes a person uses to sign in.

    Admitted in the publication's lane like any request, but no credential is
    asked for: asking for a sign-in link is what a person without one does.
    """

    return await _resolve_and_admit(request, token, audit=False, authenticate=False)


async def audited_public_app(
    request: Request, token: str = Path(description=APP_PATH_DESCRIPTION)
) -> PublicAppRequest:
    """As :func:`admitted_public_app`, auditing a refused link: the manifest's gate."""

    return await _resolve_and_admit(request, token, audit=True)


def public_app_reader(app: PublicAppRequest = Depends(admitted_public_app)) -> AuthUser:
    """The principal the read handlers run as."""
    return app.principal


def readable_project(app: PublicAppRequest, requested: Any) -> uuid.UUID:
    """The project a public read runs against.

    ``requested`` is what the visitor named: nothing (the publication's own
    project; so is the nil id the hosted page tells embedded panes the project is,
    which is no project's), or a project id. Only the publication's project and the source
    projects its owners approved are readable. Anything else, an id that is
    not a project id included, is refused exactly as a missing project is, so
    the answer reveals nothing about projects the app does not read.
    """

    if requested is None or requested == "" or str(requested) == NO_PROJECT_ID:
        return app.scope.project_id
    try:
        project = requested if isinstance(requested, uuid.UUID) else uuid.UUID(str(requested))
    except ValueError:
        raise public_not_found() from None
    if project == app.scope.project_id or project in app.scope.source_project_ids:
        return project
    raise public_not_found()


def public_app_project_id(
    project_id: str | None = Query(
        default=None,
        description=(
            "A source project this app reads. Omitted, the read is of the project the app "
            "was published from."
        ),
    ),
    app: PublicAppRequest = Depends(admitted_public_app),
) -> uuid.UUID:
    """The one project a public request reads: its own, or an approved source."""
    return readable_project(app, project_id)


__all__ = [
    "NOT_FOUND",
    "NO_STORE_HEADERS",
    "PUBLIC_HEADERS",
    "VIEWER_PRIVATE_HEADERS",
    "VISITOR_HEADER",
    "SIGN_IN_REALM",
    "PublicAppRequest",
    "admission_scopes",
    "authenticate_end_user",
    "admitted_public_app",
    "audited_public_app",
    "public_app_entry",
    "public_app_project_id",
    "public_app_reader",
    "public_budget_exceeded",
    "public_not_found",
    "readable_project",
    "resolve_scope",
    "sign_in_required",
]
