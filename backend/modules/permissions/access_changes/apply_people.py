"""Access change operations on roles, project members and person-record links.

Each returns the operation that undoes it. Role changes need the approver's
``tenant.user.manage``. Member changes need ``project.member.manage`` in the
project, and a member can never be given capabilities the approver lacks.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

from sqlmodel import col, select

from backend.models.access.role_definitions import RoleDefinition
from backend.models.projects.members import ProjectMember
from backend.modules.events.bus import build_domain_event, publish_and_persist
from backend.modules.permissions import members as project_members
from backend.modules.permissions import role_definitions as roles
from backend.modules.permissions import role_deletion
from backend.modules.permissions.access_changes import operations as ops
from backend.modules.permissions.access_changes.apply_context import Context
from backend.modules.permissions.data_access import person_links


def _require_tenant_capability(c: Context, capability: str, action: str) -> None:
    if capability not in c.approver.tenant_capabilities:
        raise PermissionError(f"{action} needs the {capability} permission")


def _project_role(c: Context, role_id: uuid.UUID) -> RoleDefinition:
    role = roles.get_role(c.session, role_id, tenant_id=c.project.tenant_id)
    if role is None:
        raise roles.RoleNotAssignableError("That role does not exist in this organization")
    if role.project_id != c.project_id:
        raise roles.RoleNotAssignableError(
            "An access change edits this project's own roles. Change shared roles under Roles."
        )
    return role


def _create_role(c: Context, op: ops.CreateRole) -> ops.Operation:
    assert op.id is not None
    _require_tenant_capability(c, "tenant.user.manage", "Creating a role")
    if op.copy_from_role_id is not None:
        source = roles.require_assignable_role(
            c.session,
            op.copy_from_role_id,
            tenant_id=c.project.tenant_id,
            project_id=c.project_id,
            scope="project",
        )
        capabilities: frozenset[str] = roles.resolved_capabilities(source)
    else:
        capabilities = frozenset(op.capabilities or ())
    row = roles.create_role(
        c.session,
        tenant_id=c.project.tenant_id,
        key=op.key,
        name=op.name,
        description=op.description,
        capabilities=capabilities,
        actor_capabilities=c.approver.tenant_capabilities,
        project_id=c.project_id,
        scope="project",
        created_by=c.approver.actor.user_id,
        identifier=op.id,
    )
    c.audit("access.role.created", "role_definition", row.id, key=row.key, scope=row.scope)
    return ops.DeleteRole(role_id=row.id)


def _update_role(c: Context, op: ops.UpdateRole) -> ops.Operation:
    _require_tenant_capability(c, "tenant.user.manage", "Changing a role")
    before = _project_role(c, op.role_id)
    inverse = ops.UpdateRole(
        role_id=before.id,
        name=before.name,
        description=before.description or "",
        capabilities=tuple(sorted(roles.resolved_capabilities(before))),
    )
    roles.update_role(
        c.session,
        op.role_id,
        tenant_id=c.project.tenant_id,
        actor_capabilities=c.approver.tenant_capabilities,
        name=op.name,
        description=op.description,
        capabilities=op.capabilities,
    )
    c.audit("access.role.updated", "role_definition", op.role_id)
    return inverse


def _delete_role(c: Context, op: ops.DeleteRole) -> ops.Operation:
    _require_tenant_capability(c, "tenant.user.manage", "Deleting a role")
    before = _project_role(c, op.role_id)
    inverse = ops.CreateRole(
        id=uuid.uuid4(),
        key=before.key,
        name=before.name,
        description=before.description,
        capabilities=tuple(sorted(roles.resolved_capabilities(before))),
    )
    role_deletion.delete_role(c.session, op.role_id, tenant_id=c.project.tenant_id)
    c.audit("access.role.deleted", "role_definition", op.role_id)
    return inverse


def _membership(c: Context, user_id: uuid.UUID) -> ProjectMember | None:
    return c.session.scalars(
        select(ProjectMember).where(
            col(ProjectMember.project_id) == c.project_id, col(ProjectMember.user_id) == user_id
        )
    ).first()


def _require_member_manager(c: Context, user_id: uuid.UUID) -> None:
    if "project.member.manage" not in c.approver.project_capabilities:
        raise PermissionError("Changing project members needs the project.member.manage permission")
    if user_id == c.project.owner_id:
        raise roles.RoleNotAssignableError("The project owner's access is implicit")


def _set_member_role(c: Context, op: ops.SetMemberRole) -> ops.Operation:
    _require_member_manager(c, op.user_id)
    role = roles.require_assignable_role(
        c.session,
        op.role_id,
        tenant_id=c.project.tenant_id,
        project_id=c.project_id,
        scope="project",
    )
    if roles.resolved_capabilities(role) - c.approver.project_capabilities:
        raise PermissionError("A member cannot be granted capabilities you do not hold")
    current = _membership(c, op.user_id)
    if current is None:
        project_members.add_member_with_role_id(
            c.session,
            project_id=c.project_id,
            user_id=op.user_id,
            role_id=role.id,
            added_by=c.approver.actor.user_id,
        )
        inverse: ops.Operation = ops.RemoveMember(user_id=op.user_id)
        verb = "project.member.added"
    else:
        inverse = ops.SetMemberRole(user_id=op.user_id, role_id=current.role_id)
        project_members.set_role_id(
            c.session, project_id=c.project_id, user_id=op.user_id, role_id=role.id
        )
        verb = "project.member.role_changed"
    _publish_member_event(c, verb, op.user_id, role.id)
    return inverse


def _remove_member(c: Context, op: ops.RemoveMember) -> ops.Operation:
    _require_member_manager(c, op.user_id)
    current = _membership(c, op.user_id)
    if current is None:
        raise roles.RoleNotAssignableError("That person is not a member of this project")
    inverse = ops.SetMemberRole(user_id=op.user_id, role_id=current.role_id)
    project_members.remove_member(c.session, project_id=c.project_id, user_id=op.user_id)
    _publish_member_event(c, "project.member.removed", op.user_id, current.role_id)
    return inverse


def _publish_member_event(c: Context, verb: str, user_id: uuid.UUID, role_id: uuid.UUID) -> None:
    if c.approver.validating:
        return
    publish_and_persist(
        c.session,
        build_domain_event(
            verb=verb,
            actor_id=c.approver.actor.user_id,
            project_id=c.project_id,
            payload={
                "user_id": str(user_id),
                "role_id": str(role_id),
                "change_set_id": str(c.change_set_id),
            },
        ),
    )


def _set_person_links(c: Context, op: ops.SetPersonLinks) -> ops.Operation:
    previous = person_links.replace_links(
        c.session,
        c.project_id,
        c.approver.actor,
        op.principal_kind,
        op.principal_id,
        op.entity_ids,
    )
    c.applied.links_changed = True
    c.audit(
        "access.person.linked",
        "access_person",
        c.approver.actor.user_id,
        principal_kind=op.principal_kind,
        principal_id=op.principal_id,
        records=[str(entity_id) for entity_id in op.entity_ids],
    )
    return ops.SetPersonLinks(
        principal_kind=op.principal_kind, principal_id=op.principal_id, entity_ids=tuple(previous)
    )


PEOPLE_HANDLERS: dict[type, Callable[[Context, Any], ops.Operation]] = {
    ops.CreateRole: _create_role,
    ops.UpdateRole: _update_role,
    ops.DeleteRole: _delete_role,
    ops.SetMemberRole: _set_member_role,
    ops.RemoveMember: _remove_member,
    ops.SetPersonLinks: _set_person_links,
}
