"""Transport-agnostic tenant capability checks for core, modules, and API routes."""

from __future__ import annotations

import uuid

from backend.core.auth.base import AuthUser


def has_tenant_capability(
    user: AuthUser, capability: str, *, tenant_id: uuid.UUID | None = None
) -> bool:
    """Whether the caller holds ``capability`` on ``tenant_id`` (default: ambient).

    Pass ``tenant_id`` only when another gate has already confined it to the
    caller, such as a project's tenant after ``verify_project_access``.
    """
    if user.is_admin:
        return True
    return capability in caller_tenant_capabilities(user, tenant_id=tenant_id)


def is_administrator(actor: AuthUser) -> bool:
    """Whether ``actor`` holds the reserved ``tenant.administer`` capability."""
    return has_tenant_capability(actor, "tenant.administer")


def caller_tenant_capabilities(
    user: AuthUser, *, tenant_id: uuid.UUID | None = None
) -> frozenset[str]:
    """Resolve the caller's tenant capabilities for the ambient or explicit tenant."""
    from backend.core.middleware.tenant_context import get_tenant_id

    if getattr(user, "granted_project_ids", None) is not None:
        return frozenset()

    return owner_tenant_capabilities(
        user, tenant_id=tenant_id or get_tenant_id() or user.tenant_id
    )


def owner_tenant_capabilities(
    user: AuthUser, *, tenant_id: uuid.UUID | None
) -> frozenset[str]:
    """The tenant grants held by ``user``'s own principal id in ``tenant_id``."""
    from backend.core.db.session import get_session
    from backend.modules.permissions.tenant_roles import resolve_tenant_capabilities

    try:
        user_id = uuid.UUID(str(user.user_id))
    except (TypeError, ValueError):
        return frozenset()

    with get_session() as session:
        return resolve_tenant_capabilities(
            session,
            tenant_id=tenant_id,
            user_id=user_id,
            principal_kind=getattr(user, "principal_kind", "user") or "user",
        )


__all__ = [
    "caller_tenant_capabilities",
    "has_tenant_capability",
    "is_administrator",
    "owner_tenant_capabilities",
]
