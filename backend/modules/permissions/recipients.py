"""Who to notify, resolved by capability instead of by role string.

Four fan-outs asked the same question the same wrong way:
``select(ProjectMember).where(role == "admin")``. That is wrong in three
independent directions, and each one is a bug rather than a style point.

**It names a role, not an authority.** A notification exists because somebody needs
to act -- approve a run, review a writeback, look at a failing projection. "Admin"
is a proxy for that, and the moment a custom role can hold
``operation.run.approve`` without being admin, the proxy stops matching. Contract 5
of the authorization plan forbids selecting a legacy role column for exactly this
reason.

**It misses group grants.** A user whose admin access comes from a group is not in
``project_members`` at all, so today they are silently not notified about work they
are responsible for. That is a live defect, not a latent one.

**It notifies deactivated accounts.** Nothing filtered ``users.is_active``, so a
revoked employee kept accumulating in-app notifications.

Service accounts cannot be recipients and are not a special case here: their
principal ids live in ``service_accounts``, a different table from ``users.id``, so
the join simply does not match them.

The tenant predicate goes on the GROUP, not on the membership row. Legacy
``group_members`` rows carry a NULL tenant, so filtering the membership row drops
real members of a real group -- the same read/write asymmetry that produced the D4
family of bugs.
"""

from __future__ import annotations

import uuid

from sqlmodel import Session, col, select

from backend.core.authz.builtin_roles import PROJECT_SCOPED_CAPABILITIES
from backend.models.access.groups import Group, GroupMember, ProjectGroupMember
from backend.models.access.role_definitions import RoleDefinition
from backend.models.access.users import User
from backend.models.projects.members import ProjectMember
from backend.models.projects.projects import Project
from backend.modules.permissions.role_definitions import resolved_capabilities


def _role_ids_holding(
    session: Session, *, project_id: uuid.UUID, capability: str
) -> list[uuid.UUID]:
    """The roles GRANTED ON THIS PROJECT whose capability set holds ``capability``.

    This is the join the previous version said it would become, and resolving each
    role through ``resolved_capabilities`` is the point: a built-in answers from
    code, a tenant-authored role from its stored list. That is the difference
    between a recipient set that knows about custom roles and one that can only
    ever see viewer/editor/admin.

    Bounded to the roles this project's own grants reference, rather than every
    project-scoped role in the deployment. Two reasons, and the second is why it
    is not simply filtered by the project's tenant:

    * cost -- a notification fan-out otherwise loads the whole table, which grows
      with every tenant, to answer a question about one project, and
    * it assumes nothing about which tenant a referenced role belongs to. Filtering
      by the project's tenant would silently drop a recipient whose grant points at
      a role recorded under another tenant, and dropping recipients is exactly the
      direction a notification path must not fail in.

    The capability filter runs in Python because a built-in's set is composed in
    code and is not in the row to be queried.
    """
    granted = (
        select(col(ProjectMember.role_id)).where(col(ProjectMember.project_id) == project_id)
    ).union(
        select(col(ProjectGroupMember.role_id)).where(
            col(ProjectGroupMember.project_id) == project_id
        )
    )
    rows = session.scalars(select(RoleDefinition).where(col(RoleDefinition.id).in_(granted))).all()
    return [row.id for row in rows if capability in resolved_capabilities(row)]


def project_principals_with_capability(
    session: Session,
    *,
    project_id: uuid.UUID,
    capability: str,
    include_owner: bool = True,
) -> set[uuid.UUID]:
    """Active users who hold ``capability`` on the project, however they got it.

    ``include_owner`` is on by default because the resolver grants the project
    owner every project capability, so omitting them would produce a recipient set
    that disagrees with what the gates allow.
    """
    recipients: set[uuid.UUID] = set()

    # The owner FIRST, and deliberately not behind the role lookup below. The
    # resolver grants the owner every project capability without a grant row, so a
    # project with no memberships at all still has one recipient. Gating this on
    # the role lookup dropped the owner from every such project -- the exact
    # direction this function must not fail in.
    #
    # "Every project capability" is literally PROJECT_SCOPED_CAPABILITIES, which is
    # what the resolver hands an owner, so a name outside that set is held by
    # nobody -- owner included. Asking the resolver's own rule rather than assuming
    # the owner holds whatever was passed is what keeps an unrecognised capability
    # from quietly notifying them.
    if include_owner and capability in PROJECT_SCOPED_CAPABILITIES:
        project = session.get(Project, project_id)
        if project is not None and project.owner_id is not None:
            owner_active = session.exec(
                select(col(User.id))
                .where(col(User.id) == project.owner_id)
                .where(col(User.is_active).is_(True))
            ).first()
            if owner_active is not None:
                recipients.add(project.owner_id)

    # Roles that actually hold the capability, resolved from the role ROWS rather
    # than by mapping the capability to built-in names. That is what makes this
    # answer correctly for a custom role: a tenant-defined role holding
    # `operation.run.approve` is now a recipient, where the name-based version
    # could only ever see viewer/editor/admin.
    role_ids = _role_ids_holding(session, project_id=project_id, capability=capability)
    if not role_ids:
        return recipients

    direct = session.exec(
        select(col(ProjectMember.user_id))
        .join(User, col(User.id) == col(ProjectMember.user_id))
        .where(col(ProjectMember.project_id) == project_id)
        .where(col(ProjectMember.role_id).in_(role_ids))
        .where(col(User.is_active).is_(True))
    ).all()
    recipients.update(user_id for user_id in direct if user_id is not None)

    # Group-granted access. The tenant predicate belongs on the group; see the
    # module docstring.
    via_group = session.exec(
        select(col(GroupMember.user_id))
        .join(Group, col(Group.id) == col(GroupMember.group_id))
        .join(ProjectGroupMember, col(ProjectGroupMember.group_id) == col(Group.id))
        .join(User, col(User.id) == col(GroupMember.user_id))
        .where(col(ProjectGroupMember.project_id) == project_id)
        .where(col(ProjectGroupMember.role_id).in_(role_ids))
        .where(col(User.is_active).is_(True))
    ).all()
    recipients.update(user_id for user_id in via_group if user_id is not None)

    return recipients


__all__ = ["project_principals_with_capability"]
