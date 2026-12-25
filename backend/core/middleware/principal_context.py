"""The authenticated principal a request or job acts for.

Database row-level security reads the principal from transaction settings
stamped by :mod:`backend.core.db.access_settings`; this module holds the
ambient value those settings are derived from. Like the tenant scope it is
request-isolated: the HTTP tenant middleware resets it for every request, the
auth dependency stamps it once the caller is resolved. Worker messages restore
their initiating principal or explicitly select a reviewed system scope.
"""

from __future__ import annotations

import sys
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from backend.core.auth.request_identity import verified_http_caller_scope
from backend.core.middleware.tenant_read_context import get_tenant_read, set_tenant_read

PrincipalKind = Literal["user", "service_account", "public_app", "guest"]


@dataclass(frozen=True)
class AccessPrincipal:
    kind: PrincipalKind
    principal_id: str
    # Identity authority, independent of active tenant scope. Cross-tenant routes
    # must still use is_system_admin_request. Never stamped from request flags.
    system_admin: bool = False
    # The one project this principal reads without holding it through project
    # membership: the project of the published app a viewer or guest opened, or
    # of the view-as session a request runs in. Row-level security admits that
    # project beside the principal's readable projects. Never set for a person
    # reading as themselves.
    viewer_project_id: UUID | None = None
    # The publication whose source projects this principal also reads: the app
    # a viewer opened, or the app a view-as session views. Row-level security
    # resolves the approved sources from it (``lodge_viewer_source_projects``);
    # it names no project itself, and it is meaningful only beside the
    # publication's own ``viewer_project_id``.
    viewer_publication_id: UUID | None = None


_current_principal: ContextVar[AccessPrincipal | None] = ContextVar(
    "lodge_access_principal", default=None
)
_http_request: ContextVar[bool] = ContextVar("lodge_http_request_access", default=False)


def in_http_request() -> bool:
    return _http_request.get()


@contextmanager
def request_principal_scope() -> Iterator[None]:
    """Requests cannot inherit a privileged worker scope through an in-process API call."""
    from backend.core.middleware.view_as_context import view_as_scope

    token = _http_request.set(True)
    previous_read = get_tenant_read()
    set_tenant_read(None)
    try:
        with principal_scope(None), verified_http_caller_scope(None), view_as_scope(None):
            yield
    finally:
        set_tenant_read(previous_read)
        _http_request.reset(token)


def get_access_principal() -> AccessPrincipal | None:
    return _current_principal.get()


def set_request_principal(
    kind: PrincipalKind, principal_id: str, *, system_admin: bool = False
) -> None:
    """Record the authenticated caller; the first stamp in a request wins.

    Mirrors ``set_current_tenant_id``: a later dependency in the same request
    must not replace the identity the request authenticated as.
    """
    if _current_principal.get() is None:
        _current_principal.set(
            AccessPrincipal(kind=kind, principal_id=principal_id, system_admin=system_admin)
        )


def replace_request_principal(principal: AccessPrincipal) -> None:
    """Replace the authenticated caller's stamp with the person they view as.

    Called only by view-as, after the administrator authenticated and their
    session was checked: the rest of the request runs as that person.
    """
    _current_principal.set(principal)


@contextmanager
def principal_scope(principal: AccessPrincipal | None) -> Iterator[None]:
    """Run a unit of work as ``principal``; None grants no governed access."""
    token = _current_principal.set(principal)
    try:
        yield
    finally:
        _current_principal.reset(token)


def clear_access_principal() -> None:
    """Reset to no principal; used between worker messages."""
    _current_principal.set(None)


def worker_system_access_active() -> bool:
    """Whether this process is currently inside a booted worker's system scope.

    Avoids importing ``backend.workers`` on API requests (importing that package
    eagerly loads Dramatiq, the model registry, and every actor module, adding
    several seconds to a fresh API replica's cold path). A booted worker has
    already loaded ``backend.workers.access_context`` during process startup.
    """
    worker_context = sys.modules.get("backend.workers.access_context")
    return bool(worker_context is not None and worker_context.system_access_active())
