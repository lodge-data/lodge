"""The single definition of a system-admin request.

This predicate is a security boundary: it separates a deployment operator
from a tenant administrator, and every checker must share it rather than restate
it. Restating it is how a tenant admin ends up on a cross-tenant surface.

It lives in ``backend/core`` rather than beside the FastAPI dependencies that
first needed it, because the project authorization resolver in
``backend/core/authz`` also has to ask the question, and ``backend/core`` may not
import ``backend/api`` (``scripts/check_architecture.py`` enforces that).
``backend.api.auth.dependencies`` re-exports it, so there is still exactly one
definition and every existing import path keeps working.
"""

from __future__ import annotations

from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import get_tenant_id


def is_system_admin_user(user: AuthUser) -> bool:
    """Authenticated deployment administrator, regardless of active tenant scope."""
    return user.is_admin and user.tenant_id is None


def is_system_admin_request(user: AuthUser) -> bool:
    """An admin principal with no home tenant AND no ambient tenant scope.

    The ``is_admin`` check is deliberate even though current callers sit behind
    ``require_admin``: a NULL-tenant non-admin must never satisfy this from a
    future call site.
    """
    return is_system_admin_user(user) and get_tenant_id() is None


__all__ = ["is_system_admin_request", "is_system_admin_user"]
