from __future__ import annotations

import uuid
from typing import Any, Optional

import sqlalchemy as sa
from fastapi import HTTPException, status
from sqlmodel import Session, col, select


def tenant_mismatch(
    caller_tenant_id: Optional[uuid.UUID],
    project_tenant_id: Optional[uuid.UUID],
) -> bool:
    """Return True when the caller's tenant and project's tenant disagree.

    A ``None`` caller tenant means there is no tenant scope to compare, such as
    a sysadmin or legacy raw user id call. A ``None`` project tenant represents
    a legacy row and remains visible.
    """
    return (
        caller_tenant_id is not None
        and project_tenant_id is not None
        and project_tenant_id != caller_tenant_id
    )


def get_project_for_owner_access(
    session: Session,
    project_id: uuid.UUID,
    user_or_id: Any,
    *,
    is_admin: bool = False,
) -> Any | None:
    """Return the project when the caller is admin/owner and tenant-compatible."""
    from backend.core.auth.base import AuthUser
    from backend.models.projects.projects import Project

    if isinstance(user_or_id, AuthUser):
        user_id_str = user_or_id.user_id
        # An agent run's principal, and a project-scoped key of an administrator,
        # owns-or-administers as its owner, but only inside its allowlist, which
        # is checked below before anything else (as in ``resolve_project_authz``).
        admin_flag = user_or_id.is_admin or (
            user_or_id.key_owner_is_admin
            and (
                user_or_id.delegated_project_authority or user_or_id.granted_project_ids is not None
            )
        )
        caller_tenant_id: Optional[uuid.UUID] = user_or_id.tenant_id
        granted_projects = user_or_id.granted_project_ids
    else:
        user_id_str = str(user_or_id)
        admin_flag = is_admin
        caller_tenant_id = None
        granted_projects = None

    # Second authorization path into a project, so it carries the same
    # key-scope gate as ``resolve_project_authz``; otherwise an owner-access
    # route would hand a project-scoped key a project it cannot reach
    # through the role path.
    if granted_projects is not None and project_id not in granted_projects:
        return None

    project = session.get(Project, project_id)
    if project is None:
        return None

    if tenant_mismatch(caller_tenant_id, project.tenant_id):
        return None

    if not admin_flag and str(project.owner_id) != user_id_str:
        return None
    return project


def verify_project_access(
    session: Session,
    project_id: uuid.UUID,
    user_or_id: Any,
    detail: str = "Project not found",
    *,
    is_admin: bool = False,
    capability: str = "project.read",
) -> Any:
    """Return the project when the caller may open it and holds ``capability``.

    Opening a project means the resolved grant includes ``project.read``. It
    never means "holds every capability of some built-in role": a tenant-authored
    role narrower than ``viewer`` (for example one without
    ``asset.read.content``) must still reach the routes its capabilities cover.

    ``capability`` is the route's own requirement. A route with no other
    capability gate names the one it needs here, so a narrow role that can
    open the project is still refused the surfaces it was built to exclude.
    ``test_project_access_names_its_capability_contract`` enforces that.

    Every denial is a 404 so a caller cannot probe for project existence.
    """
    from backend.core.authz.capabilities import KNOWN_CAPABILITIES, UnknownCapabilityError
    from backend.core.authz.resolver import resolve_project_authz
    from backend.models.projects.projects import Project

    if capability not in KNOWN_CAPABILITIES:
        raise UnknownCapabilityError(f"Unknown project access capability {capability!r}")
    authz = resolve_project_authz(session, project_id, user_or_id, is_admin=is_admin)
    # The resolver already returns None for a grant without project.read.
    if authz is None or not authz.can(capability):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=detail)
    project = session.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=detail)
    from backend.core.middleware.principal_context import in_http_request
    from backend.core.middleware.tenant_context import set_current_tenant_id

    if in_http_request():
        set_current_tenant_id(project.tenant_id)
    return project


def stored_user_principal(
    session: Session, user_id: uuid.UUID | str, detail: str = "Project not found"
) -> Any:
    """The ``User`` row to pass to ``verify_project_access`` for a user who is
    not the request principal: a connection's owner, or the person a background
    run acts for.

    A bare id resolves as a non-admin with no home tenant, which refuses a
    system administrator who reaches the project without a membership row. The
    stored row carries their real ``is_admin`` and ``tenant_id``, so the answer
    is exactly what that person has, never more. A missing or deactivated user
    has nothing: the row's admin flag must not outlive the account. Refused as
    404 like every other project denial.
    """
    from backend.models.access.users import User

    try:
        user_uuid = user_id if isinstance(user_id, uuid.UUID) else uuid.UUID(str(user_id))
    except ValueError:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=detail) from None
    user = session.get(User, user_uuid)
    if user is None or not user.is_active:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=detail)
    return user


def visible_project_ids(
    session: Session,
    user_or_id: Any,
    *,
    is_admin: bool = False,
    tenant_id: Optional[uuid.UUID] = None,
) -> set[uuid.UUID]:
    """Project IDs where the caller has at least viewer access."""
    from backend.core.auth.base import AuthUser
    from backend.models.access.groups import GroupMember, ProjectGroupMember
    from backend.models.access.role_definitions import RoleDefinition
    from backend.models.projects.members import ProjectMember
    from backend.models.projects.projects import Project
    from backend.modules.permissions.tenant_roles import resolve_tenant_capabilities

    if isinstance(user_or_id, AuthUser):
        user_id_str = user_or_id.user_id
        admin_flag = user_or_id.is_admin
        caller_tenant: Optional[uuid.UUID] = user_or_id.tenant_id
        granted_projects = user_or_id.granted_project_ids
    else:
        user_id_str = str(user_or_id)
        admin_flag = is_admin
        caller_tenant = tenant_id
        granted_projects = None

    # A frozen key (an empty allowlist) reaches nothing at all.
    if granted_projects is not None and not granted_projects:
        return set()

    # An agent run's principal, and an administrator's project-scoped key, list
    # exactly the allowlisted projects the resolver admits them to, so listing
    # and point checks cannot disagree.
    # A hypothetical member being viewed has no rows to list from either.
    if isinstance(user_or_id, AuthUser) and (
        user_or_id.delegated_project_authority
        or (user_or_id.key_owner_is_admin and granted_projects is not None)
        or user_or_id.view_as_role_id is not None
        or bool(user_or_id.view_as_group_ids)
    ):
        from backend.core.authz.resolver import resolve_project_authz

        return {
            project_id
            for project_id in granted_projects or []
            if resolve_project_authz(session, project_id, user_or_id) is not None
        }

    def _narrow(stmt: Any, column: Any) -> Any:
        if granted_projects is not None:
            stmt = stmt.where(col(column).in_(list(granted_projects)))
        return stmt

    if admin_flag:
        if caller_tenant is not None:
            admin_stmt = select(Project.id).where(
                sa.or_(
                    col(Project.tenant_id) == caller_tenant,
                    col(Project.tenant_id).is_(None),
                )
            )
        else:
            admin_stmt = select(Project.id)
        return set(session.scalars(_narrow(admin_stmt, Project.id)).all())

    try:
        user_uuid = uuid.UUID(user_id_str)
    except (ValueError, AttributeError):
        return set()

    # A grant lists its project only when its role holds project.read, the same
    # rule the resolver applies, so listing and opening cannot disagree.
    owned = _narrow(select(Project.id).where(Project.owner_id == user_uuid), Project.id)
    direct = _narrow(
        select(ProjectMember.project_id)
        .join(RoleDefinition, col(RoleDefinition.id) == col(ProjectMember.role_id))
        .where(ProjectMember.user_id == user_uuid)
        .where(col(RoleDefinition.grants_project_read).is_(True)),
        ProjectMember.project_id,
    )
    via_group = _narrow(
        select(ProjectGroupMember.project_id)
        .join(GroupMember, col(GroupMember.group_id) == col(ProjectGroupMember.group_id))
        .join(RoleDefinition, col(RoleDefinition.id) == col(ProjectGroupMember.role_id))
        .where(GroupMember.user_id == user_uuid)
        .where(col(RoleDefinition.grants_project_read).is_(True)),
        ProjectGroupMember.project_id,
    )
    ids: set[uuid.UUID] = set()
    for stmt in (owned, direct, via_group):
        ids.update(session.scalars(stmt).all())

    # A tenant role carrying project.read grants every project in that tenant.
    # Project-scoped API keys never reach this branch: their allowlist is the
    # narrower authority and tenant grants must not widen it.
    if granted_projects is None:
        tenant_capabilities = resolve_tenant_capabilities(
            session,
            tenant_id=caller_tenant,
            user_id=user_uuid,
        )
        if "project.read" in tenant_capabilities:
            tenant_projects = select(Project.id)
            if caller_tenant is None:
                tenant_projects = tenant_projects.where(col(Project.tenant_id).is_(None))
            else:
                tenant_projects = tenant_projects.where(
                    sa.or_(
                        col(Project.tenant_id) == caller_tenant,
                        col(Project.tenant_id).is_(None),
                    )
                )
            ids.update(session.scalars(tenant_projects).all())

    if caller_tenant is not None and ids:
        tenant_ok = set(
            session.scalars(
                select(Project.id).where(
                    col(Project.id).in_(list(ids)),
                    sa.or_(
                        col(Project.tenant_id).is_(None),
                        col(Project.tenant_id) == caller_tenant,
                    ),
                )
            ).all()
        )
        ids &= tenant_ok

    return ids
