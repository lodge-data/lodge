"""Project context middleware.

Extracts the active project_id from common URL-path shapes + the
``?project_id=`` query parameter and stores it in a contextvar
so the JSON logger can emit it as a top-level field on every
log line during the request.

Project context is inferred, not asserted: absence is silent
(no errors, contextvar stays None). Authoritative access checks
are still owned by ``verify_project_access`` at the endpoint
layer; this middleware only observes.

URL shapes recognized:
- ``/api/projects/{uuid}/...``
- ``/api/assets/{kind}/{uuid}?project_id={uuid}``
- anywhere with ``?project_id={uuid}``

The first valid match wins. Malformed UUIDs are ignored silently.
"""

from __future__ import annotations

import re
import uuid
from contextvars import ContextVar
from typing import Optional

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

_current_project_id: ContextVar[Optional[uuid.UUID]] = ContextVar("lodge_project_id", default=None)

# ``/projects/{uuid}/...`` or ``/api/projects/{uuid}/...``.
# Anchored on a UUID-shape segment followed by ``/`` or
# end-of-string so a bare ``/projects/`` list-route doesn't
# populate the contextvar.
#
# Observation-only contextvar: any future URL that happens to
# contain the substring ``/projects/<uuid>`` would populate
# too, which is harmless for logging. If a downstream ever
# treats ``get_project_id()`` as authoritative access input,
# this regex is NOT the right source — use ``verify_project_access``.
_PATH_RE = re.compile(
    r"/projects/(?P<pid>[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-"
    r"[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})(?=/|$)"
)


def get_project_id() -> Optional[uuid.UUID]:
    """Return the active request's project_id, or ``None`` when
    the request isn't project-scoped."""
    return _current_project_id.get()


def _parse_uuid(raw: Optional[str]) -> Optional[uuid.UUID]:
    if raw is None:
        return None
    try:
        return uuid.UUID(raw.strip())
    except (ValueError, AttributeError):
        return None


def _extract_project_id(request: Request) -> Optional[uuid.UUID]:
    # Path match takes precedence over query-param — a URL like
    # ``/api/projects/A/...?project_id=B`` is unambiguously
    # scoped to A.
    m = _PATH_RE.search(request.url.path)
    if m is not None:
        pid = _parse_uuid(m.group("pid"))
        if pid is not None:
            return pid
    # Fall back to ``?project_id=<uuid>``. Starlette's
    # ``query_params`` is a multi-dict; use ``get`` for the
    # first occurrence only.
    return _parse_uuid(request.query_params.get("project_id"))


class ProjectContextMiddleware(BaseHTTPMiddleware):
    """Populate the project-id contextvar for the duration of
    every request that names a project in path or query."""

    async def dispatch(self, request: Request, call_next) -> Response:
        pid = _extract_project_id(request)
        token = _current_project_id.set(pid)
        try:
            return await call_next(request)
        finally:
            _current_project_id.reset(token)
