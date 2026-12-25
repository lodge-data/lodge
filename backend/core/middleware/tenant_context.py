"""Tenant context middleware + opt-in query filter.

The per-request tenant scope gets populated after authentication:

1. ``TenantContextMiddleware`` initializes the contextvar to
   ``None`` for request isolation and resets it after the response.
   It deliberately does not trust ``X-Tenant-Id`` by itself.
2. Authentication validates the selected membership before stamping the
   request. Deployment operators retain their explicit scope override.

The contextvar is request-isolated under asyncio (each task gets
its own copy), so concurrent requests don't see each other's
tenant scope.

This module also exposes :func:`apply_tenant_filter` — an
**opt-in** query helper that adds ``WHERE tenant_id = <current>``
to a SQLAlchemy/SQLModel select. It is deliberately not a global
session-event hook: automatic filtering during incremental rollout
silently hides rows and produces confusing "row not found" errors.
Callers participate explicitly, one query site at a time.
"""

from __future__ import annotations

import uuid
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Iterator, Optional, TypeVar

from sqlalchemy.sql import Select
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from backend.core.middleware.library_context import (
    LIBRARY_FOLDER_HEADER,
    library_destination_scope,
    library_folder_scope,
    parse_library_folder,
)
from backend.core.middleware.principal_context import request_principal_scope

HEADER_NAME = "X-Tenant-Id"
REQUEST_TENANT_STATE_ATTR = "lodge_tenant_id"

_current_tenant_id: ContextVar[Optional[uuid.UUID]] = ContextVar("lodge_tenant_id", default=None)
_request_tenant_state: ContextVar[Any | None] = ContextVar(
    "lodge_request_tenant_state", default=None
)


def get_tenant_id() -> Optional[uuid.UUID]:
    """Return the tenant ID for the current request, or None if unset."""
    return _current_tenant_id.get()


def set_current_tenant_id(tenant_id: Optional[uuid.UUID]) -> None:
    """Stamp the per-request tenant contextvar.

    Called by the auth dependency after the caller is
    resolved. Cleanup relies on Starlette running the route handler
    inside a spawned asyncio task that holds its own copy of the
    contextvar state — when the task ends, the copy is discarded.
    The auth-side caller does NOT own the contextvar token, so this
    helper deliberately doesn't return one.

    When called inside an HTTP request, also publish the admitted tenant to
    response middleware through shared request state. Explicit ``tenant_scope``
    units do not change that request-level accounting scope.

    No-ops in two cases:

    * the contextvar already carries a UUID (an earlier authenticated
      dependency has already stamped the request scope)
    * the resolved ``tenant_id`` is ``None`` (legacy single-scope or
      a user without a home tenant) — writing ``None`` over ``None``
      is harmless in asyncio but pointless, and conflicts with this
      function's own "I don't track lifecycle" contract
    """
    if _current_tenant_id.get() is not None:
        return
    if tenant_id is None:
        return
    _current_tenant_id.set(tenant_id)
    request_state = _request_tenant_state.get()
    if request_state is not None:
        setattr(request_state, REQUEST_TENANT_STATE_ATTR, tenant_id)


@contextmanager
def tenant_scope(tenant_id: Optional[uuid.UUID]) -> Iterator[None]:
    """Run a unit of work under an explicit tenant scope.

    Unlike :func:`set_current_tenant_id` (request-auth semantics:
    first stamp wins, ``None`` ignored), this sets the scope
    unconditionally — including an explicit ``None`` for system work
    that must not inherit a stale scope — and always restores the
    previous value on exit. This is the required wrapper for
    background units of work (worker jobs, scheduled maintenance,
    scripts): worker threads reuse one context across jobs, so an
    unreset scope from job A would silently leak into job B.
    """
    token = _current_tenant_id.set(tenant_id)
    # A scoped item or delegated worker does not select the tenant to which the
    # entire HTTP request is metered. Suppress response-state writes while it runs.
    request_token = _request_tenant_state.set(None)
    try:
        yield
    finally:
        _request_tenant_state.reset(request_token)
        _current_tenant_id.reset(token)


def clear_tenant_context() -> None:
    """Unconditionally reset the tenant scope to ``None``.

    Used by worker middleware between messages, where token
    discipline is impossible (the set and the clear happen in
    separate middleware hooks) and the correct baseline is always
    "no scope".
    """
    _current_tenant_id.set(None)


def set_request_tenant_id(request: Any, tenant_id: Optional[uuid.UUID]) -> None:
    """Stamp tenant scope for both endpoint code and response middleware.

    ``BaseHTTPMiddleware`` runs downstream apps in a child task, so
    contextvar writes from auth dependencies are visible to endpoint
    code but not reliably visible again after ``call_next`` returns to
    outer middleware. The shared request object survives that boundary,
    which lets response-phase observers such as API metering read the
    same authenticated tenant scope.
    """

    set_current_tenant_id(tenant_id)
    setattr(request.state, REQUEST_TENANT_STATE_ATTR, get_tenant_id())


def get_request_tenant_id(request: Any) -> Optional[uuid.UUID]:
    """Return tenant scope stamped on ``request.state``, if present."""

    value = getattr(request.state, REQUEST_TENANT_STATE_ATTR, None)
    return value if isinstance(value, uuid.UUID) else None


_T = TypeVar("_T", bound=Select)


def apply_tenant_filter(stmt: _T, model: type) -> _T:
    """Add ``WHERE model.tenant_id = <current>`` to ``stmt`` when set.

    Pass-through when the contextvar is None — that means either
    (a) the deployment is single-tenant (predating multi-tenant
    scoping), or (b) the caller is acting in an explicit "no tenant
    scope" mode (e.g.
    sysadmin cross-tenant reports). Both cases want every row.

    ``model`` must declare ``tenant_id`` (every asset table does
    via :class:`backend.models.base.TenantMixin`). The helper does
    not validate that — calling against a model without the column
    raises :class:`AttributeError` at filter-construction time,
    which is the right outcome (loud, in-test).
    """
    tenant_id = _current_tenant_id.get()
    if tenant_id is None:
        return stmt
    from backend.models.access.users import User, member_ids

    if model is User:
        from sqlmodel import col

        return stmt.where(col(User.id).in_(member_ids(tenant_id)))  # type: ignore[return-value]
    return stmt.where(model.tenant_id == tenant_id)  # type: ignore[attr-defined,return-value]


def _parse(header_value: Optional[str]) -> Optional[uuid.UUID]:
    """Parse a tenant header value into a UUID, or None if invalid."""
    if header_value is None:
        return None
    value = header_value.strip()
    if not value:
        return None
    try:
        return uuid.UUID(value)
    except ValueError:
        return None


def parse_tenant_header(header_value: Optional[str]) -> Optional[uuid.UUID]:
    """Parse an ``X-Tenant-Id`` value after caller authorization."""
    return _parse(header_value)


class TenantContextMiddleware(BaseHTTPMiddleware):
    """Initialize and clear the request-local tenant context."""

    async def dispatch(self, request: Request, call_next) -> Response:
        token = _current_tenant_id.set(None)
        request_token = _request_tenant_state.set(request.state)
        try:
            try:
                folder = parse_library_folder(request.headers.get(LIBRARY_FOLDER_HEADER))
            except ValueError:
                return JSONResponse({"detail": "Invalid Library folder"}, status_code=422)
            with (
                request_principal_scope(),
                library_folder_scope(folder),
                library_destination_scope(None),
            ):
                return await call_next(request)
        finally:
            _request_tenant_state.reset(request_token)
            _current_tenant_id.reset(token)
