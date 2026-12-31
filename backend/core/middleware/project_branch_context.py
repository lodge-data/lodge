"""Project branch context propagated from the product branch header."""

from __future__ import annotations

import asyncio
import uuid

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from backend.core.auth.viewer_principal import PUBLIC_APP_PATH_PREFIX
from backend.core.ontology.branch_lookup import branch_project_and_status
from backend.core.ontology.branch_scope import selected_branch_scope

BRANCH_HEADER = "X-Lodge-Branch-Id"
BRANCH_MEDIA_QUERY = "branch_id"
PROJECT_QUERY = "project_id"
#: Tells the chat to hold a message until the branch has finished merging.
BRANCH_NOT_ACTIVE = "branch_not_active"
#: One body for a branch that does not exist and for one that belongs to another project,
#: so the header cannot be used to learn which branch ids exist.
BRANCH_PROJECT_MISMATCH = (
    "Project branch not found in the addressed project. A branch belongs to one project: "
    "omit X-Lodge-Branch-Id to read another project's Main."
)


def _branch_id(raw: str) -> uuid.UUID | None:
    try:
        return uuid.UUID(raw.strip())
    except (AttributeError, ValueError):
        return None


def _is_branch_lifecycle_path(path: str, method: str = "GET") -> bool:
    parts = path.strip("/").split("/")
    if parts[:3] != ["api", "admin", "pipelines"]:
        return False
    tail = parts[3:]
    # Reloading the control page must be able to rediscover the held branch.
    # The same URL creates branches on POST, which is not a read exemption.
    if tail == ["branches"]:
        return method in {"GET", "HEAD"}
    # A held branch still needs its control plane. The frontend keeps the
    # selected branch header while a merge/delete is running, so rejecting
    # these reads and switch controls creates a deadlock: the run cannot be
    # observed or cancelled and the user cannot leave the branch.
    if tail in (["branches", "switch-lock"], ["branches", "stop-agents"]):
        return True
    if len(tail) == 2 and tail[0] == "branch-runs":
        return True
    return (
        len(tail) == 3
        and tail[0] == "branches"
        and tail[2] in {"changes", "commits", "merge-runs"}
        or len(tail) == 3
        and tail[0] == "branch-runs"
        and tail[2] == "cancel"
    )


def _is_chat_shell_read(path: str, method: str) -> bool:
    """Reads that show the page and its chat, and none of the project's data.

    Reloading while the agent merges its branch must bring the conversation back.
    The branch's data stays refused: a running merge moves its rows, so a read
    could miss some.
    """

    if method not in {"GET", "HEAD"}:
        return False
    parts = path.strip("/").split("/")
    if parts[:1] != ["api"]:
        return False
    tail = parts[1:]
    return (
        tail[:2] == ["auth", "me"]
        or tail in (["research", "capabilities"], ["research", "models"])
        or tail[:2] == ["research", "conversations"]
        or (len(tail) == 4 and tail[:2] == ["research", "stream"])
        or tail == ["notifications", "unread-count"]
        or tail == ["broadcast", "active", "authenticated"]
        or (len(tail) == 3 and tail[0] == "projects" and tail[2] == "entitlements")
        or (tail[:1] == ["projects"] and tail[2:] == ["activity", "active-work"])
    )


def _project_id_from_path(path: str) -> uuid.UUID | None:
    parts = path.strip("/").split("/")
    if len(parts) < 3 or parts[:2] != ["api", "projects"]:
        return None
    return _branch_id(parts[2])


def _project_id_from_query(request: Request) -> uuid.UUID | None:
    """The project a route addresses with ``?project_id=``, when it names one."""

    raw = request.query_params.get(PROJECT_QUERY)
    return None if raw is None else _branch_id(raw)


def _allows_branch_query(request: Request) -> bool:
    """Allow native browser media elements to carry branch context in their URL."""

    if request.method not in {"GET", "HEAD"}:
        return False
    parts = request.url.path.strip("/").split("/")
    return (
        len(parts) == 6
        and parts[:2] == ["api", "projects"]
        and parts[3] == "files"
        and parts[5:] == ["content"]
    )


def _extract_request_credential(request: Request) -> tuple[str, bool] | None:
    """Return ``(token, allow_legacy_media_token)`` if the request carries credentials."""
    auth_header = request.headers.get("authorization")
    if auth_header:
        scheme, _, value = auth_header.partition(" ")
        if scheme.lower() == "bearer" and value.strip():
            return value.strip(), False
    api_key = request.headers.get("x-api-key")
    if api_key and api_key.strip():
        return api_key.strip(), False
    cookie_token = request.cookies.get("access_token")
    if cookie_token and cookie_token.strip():
        return cookie_token.strip(), False
    if _allows_branch_query(request):
        query_token = request.query_params.get("token")
        if query_token and query_token.strip():
            return query_token.strip(), True
    return None


def _verify_api_key_sync(token: str) -> bool:
    from backend.core.db.session import get_control_session
    from backend.modules.api_keys.service_tokens import verify_api_key

    with get_control_session() as control:
        return verify_api_key(control, token) is not None


async def _has_verified_credential(request: Request) -> bool:
    """Verify the request carries a valid JWT or active API key before branch lookup."""
    extracted = _extract_request_credential(request)
    if extracted is None:
        return False
    token, allow_legacy = extracted
    if token.startswith("exk_"):
        if len(token) > 256:
            return False
        return await asyncio.to_thread(_verify_api_key_sync, token)
    from backend.core.auth.tokens import decode_auth_token, decode_token

    if decode_auth_token(token) is not None:
        return True
    return allow_legacy and decode_token(token) is not None


class ProjectBranchContextMiddleware(BaseHTTPMiddleware):
    """Expose the selected branch to downstream reads and writes.

    This propagates context only. Endpoint project and tenant checks remain the
    authoritative access boundary.
    """

    async def dispatch(self, request: Request, call_next) -> Response:
        if request.url.path.startswith(PUBLIC_APP_PATH_PREFIX):
            # A published app reads the branch its publication is bound to; an
            # anonymous visitor's header can neither select nor probe a branch.
            return await call_next(request)
        header_branch_id = request.headers.get(BRANCH_HEADER)
        query_branch_id = (
            request.query_params.get(BRANCH_MEDIA_QUERY) if _allows_branch_query(request) else None
        )
        if (
            header_branch_id is not None
            and query_branch_id is not None
            and header_branch_id != query_branch_id
        ):
            return JSONResponse(
                status_code=400,
                content={"detail": "Conflicting project branch context"},
            )
        raw_branch_id = header_branch_id or query_branch_id
        if raw_branch_id is None:
            return await call_next(request)
        # Never query branch metadata for unauthenticated or forged credentials;
        # otherwise X-Lodge-Branch-Id becomes a pre-auth branch/project oracle.
        if not await _has_verified_credential(request):
            return await call_next(request)
        branch_id = _branch_id(raw_branch_id)
        if branch_id is None:
            return JSONResponse(
                status_code=400,
                content={"detail": f"{BRANCH_HEADER} must be a UUID"},
            )
        found = await asyncio.to_thread(branch_project_and_status, branch_id)
        path_project_id = _project_id_from_path(request.url.path)
        if found is None:
            return JSONResponse(status_code=404, content={"detail": BRANCH_PROJECT_MISMATCH})
        # The addressed project is the path's, or on routes that take it as a
        # query parameter, ``?project_id=``. Both answer 404 for a branch of
        # another project, the answer for a branch that does not exist, so the
        # header cannot be used to learn which project owns a branch id.
        addressed = path_project_id or _project_id_from_query(request)
        if addressed is not None and found[0] != addressed:
            return JSONResponse(status_code=404, content={"detail": BRANCH_PROJECT_MISMATCH})
        if (
            found[1] != "active"
            and not _is_branch_lifecycle_path(request.url.path, request.method)
            and not _is_chat_shell_read(request.url.path, request.method)
        ):
            return JSONResponse(
                status_code=409,
                content={"detail": "Project branch is not active", "code": BRANCH_NOT_ACTIVE},
            )
        with selected_branch_scope(branch_id):
            return await call_next(request)


__all__ = [
    "BRANCH_HEADER",
    "BRANCH_NOT_ACTIVE",
    "BRANCH_PROJECT_MISMATCH",
    "BRANCH_MEDIA_QUERY",
    "ProjectBranchContextMiddleware",
]
