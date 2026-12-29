"""Entering a view-as session from a request, and keeping it read only.

The request is checked before it runs: reads pass, as do the reviewed reads a
client sends as POST (the public manifest marks every operation's scopes), and
everything else, including any export or download, is refused and recorded.
The transaction is read only as well (see ``backend.core.db.access_settings``),
so a write the request check did not foresee fails in the database instead of
landing.
"""

from __future__ import annotations

import asyncio
import logging
import re
import uuid
from collections.abc import Callable
from functools import partial

from fastapi import HTTPException, Request, status
from sqlmodel import Session

from backend.api.public_contract import match_public_operation
from backend.core.auth.base import AuthUser
from backend.core.auth.request_identity import clear_verified_http_caller
from backend.core.db.session import get_control_session
from backend.core.middleware.principal_context import (
    AccessPrincipal,
    principal_scope,
    replace_request_principal,
)
from backend.core.middleware.view_as_context import (
    ViewAs,
    enter_view_as,
    read_only_detail,
    view_as_scope,
)
from backend.core.ontology.branch_scope import main_branch_scope_for_person_owned_row
from backend.models.access.view_as import AccessViewSession
from backend.modules.permissions.view_as import sessions
from backend.modules.permissions.view_as.principals import ViewedPrincipal, viewed_principal

logger = logging.getLogger(__name__)

_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
# Reads a client sends as POST that are not in the public manifest. Each reads
# only: a cohort or a record set too long for a query string. The value menu asks
# for a value's breakdown and a record set's history, in Lodge and, under its own
# prefix, in a published app.
_REVIEWED_READ_POSTS = re.compile(
    r"/api/ontology/entities/page"
    r"|/api/(?:ontology|public-apps/[^/]+)/(?:value-breakdown|value-history/records(?:/batch)?)"
)
_EXPORT_WORDS = ("export", "download")


def _is_export(request: Request) -> bool:
    segments = request.url.path.lower().split("/")
    if any(word in segment for segment in segments for word in _EXPORT_WORDS):
        return True
    return request.query_params.get("download", "").lower() in ("1", "true", "yes")


def refusal(request: Request) -> str | None:
    """What the request would do that viewing as someone forbids, or ``None``."""
    method = request.method.upper()
    if _is_export(request):
        return "export or download data"
    if method in _SAFE_METHODS:
        return None
    path = request.url.path
    operation = match_public_operation(method, path, request.scope.get("path_params"))
    if (
        operation is not None
        and operation["scopes"]
        and all(scope.startswith("read:") for scope in operation["scopes"])
    ):
        return None
    if method == "POST" and _REVIEWED_READ_POSTS.fullmatch(path):
        return None
    return "change anything"


def _audited_path(request: Request) -> str:
    """The path with its query, which carries a read's search and filters."""
    query = request.url.query
    return f"{request.url.path}?{query}" if query else request.url.path


def _audit(row: AccessViewSession, request: Request, refused: str | None) -> None:
    """Record the request in a transaction of its own, as the administrator.

    The record belongs to the administrator's session, whichever branch they
    view, so it is written outside the branch the request selected.
    """
    with (
        main_branch_scope_for_person_owned_row(),
        view_as_scope(None),
        principal_scope(AccessPrincipal("user", str(row.admin_user_id))),
        get_control_session() as session,
    ):
        sessions.record(
            session,
            row,
            request.method.upper(),
            _audited_path(request),
            refused=refused is not None,
            detail={"refused": refused} if refused else {},
        )
        session.commit()


def _unavailable(exc: sessions.SessionUnavailable) -> HTTPException:
    return _refused(exc.message, status_code=exc.status_code)


def _refused(message: str, *, status_code: int = status.HTTP_403_FORBIDDEN) -> HTTPException:
    return HTTPException(
        status_code=status_code, detail={"code": "view_as_unavailable", "message": message}
    )


def open_session(
    token: str, admin_user_id: uuid.UUID | None, request: Request
) -> tuple[AccessViewSession, ViewedPrincipal]:
    """The session ``token`` opens and who it views, or an HTTP refusal.

    A refused presentation of a real session is recorded on that session.
    """
    return _open(lambda session: sessions.resolve(session, token, admin_user_id), request)


def _open(
    find: Callable[[Session], AccessViewSession], request: Request
) -> tuple[AccessViewSession, ViewedPrincipal]:
    with get_control_session() as session:
        try:
            row = find(session)
        except sessions.SessionUnavailable as exc:
            if exc.row is not None:
                session.expunge(exc.row)
            failure: sessions.SessionUnavailable | None = exc
        else:
            failure = None
            viewed = viewed_principal(session, row)
            session.expunge(row)
    if failure is not None:
        if failure.row is not None:
            _audit(failure.row, request, failure.message)
        raise _unavailable(failure) from failure
    if viewed is None:
        raise _unavailable(
            sessions.SessionUnavailable("The person this session views is no longer active.")
        )
    return row, viewed


def admit(request: Request, row: AccessViewSession) -> ViewAs:
    """Audit the request, refuse it if it would change anything, and mark it as view-as."""
    refused = refusal(request)
    _audit(row, request, refused)
    view = ViewAs(
        session_id=row.id,
        project_id=row.project_id,
        admin_user_id=row.admin_user_id,
        label=row.label,
    )
    if refused is not None:
        logger.info("view-as session %s refused %s %s", row.id, request.method, request.url.path)
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail=read_only_detail(view, refused)
        )
    return view


def _open_and_admit(
    token: str | None, admin_user_id: uuid.UUID, request: Request
) -> tuple[ViewedPrincipal, ViewAs]:
    find = (
        partial(sessions.resolve, token=token, admin_user_id=admin_user_id)
        if token
        else partial(
            sessions.resolve_marked,
            session_id=request.query_params[sessions.QUERY],
            admin_user_id=admin_user_id,
        )
    )
    row, viewed = _open(find, request)
    if viewed.user.granted_project_ids != [row.project_id]:
        raise RuntimeError("A viewed principal must be confined to the viewed project")
    return viewed, admit(request, row)


def refuse_credential(request: Request) -> None:
    """Refuse a request from anything but a signed-in person that asks to view as someone."""
    if request.headers.get(sessions.HEADER) or request.query_params.get(sessions.QUERY):
        raise _refused("View-as is only for a signed-in person.")


async def enter_from_request(request: Request, admin: AuthUser) -> AuthUser:
    """Swap the signed-in administrator for the person they view, when asked to.

    Only a person's own browser session may view as someone: an API key, a
    service account or an app viewer presenting the header is refused. The
    session lookup and audit run on a worker thread; the request's identity is
    switched here, in the request's own context. A browser-native read names
    its session in the query instead (see ``sessions.QUERY``), which opens
    reads only: a link cannot lead a page to change anything.
    """
    token = request.headers.get(sessions.HEADER)
    marked = request.query_params.get(sessions.QUERY)
    if not token and not marked:
        return admin
    if (
        admin.principal_kind != "user"
        or admin.api_key_id is not None
        or admin.granted_scopes is not None
    ):
        refuse_credential(request)
    if not token and request.method.upper() not in _SAFE_METHODS:
        raise _refused("A view-as link opens reads only.")
    viewed, view = await asyncio.to_thread(
        _open_and_admit, token, uuid.UUID(admin.user_id), request
    )
    replace_request_principal(viewed.database)
    clear_verified_http_caller()
    enter_view_as(view)
    return viewed.user


__all__ = ["admit", "enter_from_request", "open_session", "refusal", "refuse_credential"]
