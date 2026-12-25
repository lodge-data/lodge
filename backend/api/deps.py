import uuid
from typing import TYPE_CHECKING, Any

from fastapi import HTTPException, status
from sqlmodel import Session, SQLModel, col, select

from backend.core.auth.actors import (
    parse_actor as parse_actor,
)
from backend.core.auth.asset_capability import (
    verify_asset_capability as verify_asset_capability,
)
from backend.core.auth.asset_capability import (
    verify_project_capability as verify_project_capability,
)
from backend.core.auth.project_access import verify_project_access as verify_project_access
from backend.core.auth.project_access import visible_project_ids as visible_project_ids
from backend.core.db.session import get_session as get_session
from backend.core.db.session import set_session_factory as set_session_factory
from backend.core.middleware.tenant_context import get_tenant_id
from backend.core.patches.json_patch import apply_patch as apply_patch
from backend.core.policies.compliance_gates import (
    ProjectPolicyOperation as ProjectPolicyOperation,
)
from backend.core.policies.compliance_gates import (
    record_project_disclosure as record_project_disclosure,
)
from backend.core.policies.compliance_gates import (
    verify_document_consent_active as verify_document_consent_active,
)
from backend.core.policies.compliance_gates import (
    verify_project_export_controls as verify_project_export_controls,
)
from backend.core.policies.compliance_gates import (
    verify_project_irb_active as verify_project_irb_active,
)
from backend.core.security.sql_safety import escape_ilike as escape_ilike

if TYPE_CHECKING:  # pragma: no cover - typing only
    from backend.core.auth.base import AuthUser


def require_tenant_context() -> uuid.UUID:
    """FastAPI dependency that returns the current tenant id or
    raises 400. Extracted from inline `if get_tenant_id() is None`
    pairs that were repeated across admin endpoints."""
    tenant_id = get_tenant_id()
    if tenant_id is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="tenant context required",
        )
    return tenant_id


def assert_row_tenant_visible(
    row_tenant_id: uuid.UUID | None, *, detail: str = "Not found"
) -> None:
    """Reject a tenant-scoped admin reaching a row outside their tenant.

    Admin routes that a tenant admin may legitimately use for *their own*
    tenant (managing their users, retention policies, etc.) stay on
    ``require_admin`` but must confine row access to the caller's tenant.
    A tenant-scoped caller (``get_tenant_id()`` returns their tenant) that
    resolves a row belonging to a different tenant gets a 404 -- the same
    not-found response as a nonexistent id, so no cross-tenant existence
    leaks. A system admin (no ambient tenant scope) is unrestricted and
    keeps the cross-tenant operator view.
    """
    caller_tenant = get_tenant_id()
    if caller_tenant is not None and row_tenant_id != caller_tenant:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=detail)


def assert_project_tenant_visible(
    session: Session, project_id: uuid.UUID, *, detail: str = "Project not found"
) -> None:
    """Reject a tenant-scoped caller naming a project outside their tenant.

    Admin routes that accept a caller-supplied ``project_id`` (scoping a
    webhook, broadcast, subscription, or picker to a project) call this so the
    id cannot be used to reach another tenant's project. Same contract as
    :func:`assert_row_tenant_visible`: 404 for a foreign, deployment-level, or
    missing project when the caller has an ambient tenant; a system admin is
    unrestricted.
    """
    if get_tenant_id() is None:
        return
    from backend.models.projects.projects import get_project_tenant_id

    assert_row_tenant_visible(get_project_tenant_id(session, project_id), detail=detail)


def caller_tenant_scope(user: "AuthUser") -> uuid.UUID | None:
    """The tenant a tenant-governance route confines the caller to.

    ``None`` means no tenant resolves for the caller: such a caller who is not a
    system admin must be shown nothing (fail closed), never everything.
    """
    return get_tenant_id() or user.tenant_id


def assert_row_visible_to_caller(
    user: "AuthUser", row_tenant_id: uuid.UUID | None, *, detail: str = "Not found"
) -> None:
    """404 unless ``user`` may see a row owned by ``row_tenant_id``.

    A system admin sees every row. Any other caller sees only rows whose tenant
    equals their own tenant exactly: a foreign row, a deployment-level
    (NULL-tenant) row, and a missing row are indistinguishable, and a caller
    with no resolvable tenant sees nothing.
    """
    from backend.core.auth.system_admin import is_system_admin_request

    if is_system_admin_request(user):
        return
    scope = caller_tenant_scope(user)
    if scope is None or row_tenant_id != scope:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=detail)


def assert_project_visible_to_caller(
    session: Session,
    user: "AuthUser",
    project_id: uuid.UUID,
    *,
    detail: str = "Project not found",
) -> None:
    """:func:`assert_row_visible_to_caller` for a project id (404 when missing)."""
    from backend.models.projects.projects import Project

    project = session.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=detail)
    assert_row_visible_to_caller(user, project.tenant_id, detail=detail)


def get_or_404(
    session: Session,
    model: type[SQLModel],
    record_id: uuid.UUID,
    detail: str = "Not found",
) -> Any:
    """Fetch a record by primary key or raise 404."""
    obj = session.get(model, record_id)
    if obj is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=detail)
    return obj


def get_visible_or_404(
    session: Session,
    model: type[SQLModel],
    record_id: uuid.UUID,
    detail: str = "Not found",
) -> Any:
    """:func:`get_or_404` for a branch-scoped resource, as the selected branch sees it.

    A branch that edits a Main resource gets a working copy with a new id,
    while pipelines and clients keep holding the Main id. A plain primary-key
    fetch then misses the hidden Main row, so this resolves the id through the
    branch-change link to the working copy.
    """
    from backend.core.ontology.branch_scope import visible_scoped_row_or_none

    obj = visible_scoped_row_or_none(session, model, record_id)
    if obj is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=detail)
    return obj


def get_tenant_visible_or_404(
    session: Session,
    model: type[SQLModel],
    record_id: uuid.UUID,
    detail: str = "Not found",
) -> Any:
    """:func:`get_or_404`, also 404 when the row belongs to another tenant (or
    to none) and the caller has an ambient tenant. Same contract as
    :func:`assert_row_tenant_visible`; a system admin is unrestricted."""
    obj = get_or_404(session, model, record_id, detail)
    assert_row_tenant_visible(obj.tenant_id, detail=detail)
    return obj


def verify_system_admin_user(
    user: Any,
    *,
    detail: str = "Admin privileges required",
) -> None:
    """Assert a caller is a system admin outside FastAPI dependency injection."""
    if not bool(getattr(user, "is_admin", False)):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=detail)


def hydrate_users_by_id(session: Session, user_ids: list[uuid.UUID]) -> dict[uuid.UUID, Any]:
    """Batch-load users by id into a dict for response hydration.
    Returns ``{}`` for an empty input (skipping the round trip).
    Imports ``User`` lazily to keep this module free of a hard model
    dep."""
    if not user_ids:
        return {}
    from backend.models.access.users import User

    rows = session.scalars(select(User).where(col(User.id).in_(user_ids))).all()
    return {u.id: u for u in rows}
