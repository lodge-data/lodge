"""Delete a custom role, refusing while any grant still points at it."""

from __future__ import annotations

import uuid
from typing import Any, Optional

import sqlalchemy as sa
from sqlmodel import Session, col, select

from backend.core.authz.memo import invalidate_project_authz
from backend.models.access.groups import ProjectGroupMember
from backend.models.access.requests import AccessRequest
from backend.models.access.tenant_role_grants import TenantRoleGrant
from backend.models.access.view_as import AccessPersona
from backend.models.assets.permissions import AssetPermission
from backend.models.projects.members import ProjectMember
from backend.modules.permissions.role_definitions import (
    RoleInUseError,
    RoleNotAssignableError,
    get_role,
)

# Every table whose rows reference a role. `delete_role` is only as safe as this
# list is complete: a table missing from it means the guard passes and the FK
# raises instead, which is a 500 rather than the count an operator can act on.
# `test_every_role_referencing_table_is_counted` derives the true list from the
# model metadata and fails if this one falls behind.
_ROLE_REFERENCING_MODELS: tuple[Any, ...] = (
    TenantRoleGrant,
    ProjectMember,
    ProjectGroupMember,
    AssetPermission,
    AccessRequest,
    AccessPersona,
)


def grant_count(session: Session, role_id: uuid.UUID) -> int:
    """How many grants of any kind point at this role.

    Tenant grants and all four project grant tables. The project tables joined
    here when they moved off their role string onto ``role_id`` -- before that
    they could not reference a role at all, so counting only tenant grants was
    complete; afterwards it would let a role be deleted out from under a live
    project membership and surface the FK as an IntegrityError.
    """
    total = 0
    for model in _ROLE_REFERENCING_MODELS:
        total += int(
            session.scalar(
                select(sa.func.count()).select_from(model).where(col(model.role_id) == role_id)
            )
            or 0
        )
    return total


def delete_role(
    session: Session,
    role_id: uuid.UUID,
    *,
    tenant_id: Optional[uuid.UUID],
) -> bool:
    """Delete a custom role. Refuses while grants still point at it.

    Returns False when the role does not exist. Raises :class:`RoleInUseError`
    rather than letting the FK surface an IntegrityError, and refuses built-ins
    outright: deleting one would strand every grant made from it.
    """
    role = get_role(session, role_id, tenant_id=tenant_id)
    if role is None:
        return False
    if role.builtin:
        raise RoleNotAssignableError(f"Role {role.key!r} is built in and cannot be deleted.")
    in_use = grant_count(session, role_id)
    if in_use:
        raise RoleInUseError(role_id, in_use)
    session.delete(role)
    session.flush()
    invalidate_project_authz()
    return True


__all__ = ["delete_role", "grant_count"]
