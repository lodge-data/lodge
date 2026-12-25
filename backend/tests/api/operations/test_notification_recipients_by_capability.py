"""Notification recipients are whoever holds the authority, however they got it.

Four fan-outs asked ``select(ProjectMember).where(role == "admin")``. Two things
that query gets wrong are live defects rather than latent ones:

- **A group-granted admin is not in ``project_members`` at all**, so they were never
  told about work they are responsible for approving.
- **Nothing filtered ``users.is_active``**, so a deactivated account kept
  accumulating notifications.

The third is latent: naming a role rather than an authority means the moment a
custom role can hold ``operation.run.approve`` without being admin, the recipient
list stops matching who the gates actually let act.

The capability chosen for each fan-out is govern grade, so the admitted set is the
same one the role string produced -- these tests pin that the set GREW only by the
group case and shrank only by the inactive case, not that the population changed
wholesale.
"""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session, col, select

from backend.core.authz.capabilities import Capability
from backend.models.access.groups import Group, GroupMember, ProjectGroupMember
from backend.models.access.users import User
from backend.models.projects.members import ProjectMember
from backend.models.projects.projects import Project
from backend.modules.permissions.recipients import project_principals_with_capability
from backend.modules.permissions.role_lookup import role_id_for_key

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]

_APPROVE = Capability.OPERATION_RUN_APPROVE


def _user(session: Session, project: Project, email: str, *, active: bool = True) -> User:
    row = User(
        tenant_id=project.tenant_id,
        email=email,
        display_name=email.split("@")[0],
        hashed_password="x",
        is_active=active,
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    return row


def test_a_group_granted_admin_is_a_recipient(
    db_session: Session, project: Project, admin_user: User
) -> None:
    """The live defect: this user was never notified at all."""
    member = _user(db_session, project, "group-admin@example.com")
    group = Group(tenant_id=project.tenant_id, name="Approvers")
    db_session.add(group)
    db_session.commit()
    db_session.refresh(group)
    db_session.add_all(
        [
            GroupMember(tenant_id=project.tenant_id, group_id=group.id, user_id=member.id),
            ProjectGroupMember(
                tenant_id=project.tenant_id,
                group_id=group.id,
                project_id=project.id,
                role_id=role_id_for_key(db_session, key="admin", tenant_id=project.tenant_id),
                added_by=admin_user.id,
            ),
        ]
    )
    db_session.commit()

    recipients = project_principals_with_capability(
        db_session, project_id=project.id, capability=_APPROVE
    )
    assert member.id in recipients, (
        "an admin whose access comes from a group holds the capability and must be "
        "notified; the role-column query could not see them at all"
    )


def test_a_deactivated_admin_is_not_a_recipient(
    db_session: Session, project: Project, admin_user: User
) -> None:
    revoked = _user(db_session, project, "revoked@example.com", active=False)
    db_session.add(
        ProjectMember(
            project_id=project.id,
            user_id=revoked.id,
            role_id=role_id_for_key(db_session, key="admin", tenant_id=None),
            added_by=admin_user.id,
        )
    )
    db_session.commit()

    recipients = project_principals_with_capability(
        db_session, project_id=project.id, capability=_APPROVE
    )
    assert revoked.id not in recipients


def test_a_direct_admin_is_still_a_recipient(
    db_session: Session, project: Project, admin_user: User
) -> None:
    """The anti-regression control: the population must not have narrowed."""
    direct = _user(db_session, project, "direct-admin@example.com")
    db_session.add(
        ProjectMember(
            project_id=project.id,
            user_id=direct.id,
            role_id=role_id_for_key(db_session, key="admin", tenant_id=None),
            added_by=admin_user.id,
        )
    )
    db_session.commit()

    recipients = project_principals_with_capability(
        db_session, project_id=project.id, capability=_APPROVE
    )
    assert direct.id in recipients
    assert project.owner_id in recipients, "the resolver grants the owner everything"


def test_a_plain_member_is_not_a_recipient(
    db_session: Session, project: Project, admin_user: User
) -> None:
    """Govern grade, so the admitted set is what the role string admitted."""
    member = _user(db_session, project, "member@example.com")
    db_session.add(
        ProjectMember(
            project_id=project.id,
            user_id=member.id,
            role_id=role_id_for_key(db_session, key="viewer", tenant_id=None),
            added_by=admin_user.id,
        )
    )
    db_session.commit()

    recipients = project_principals_with_capability(
        db_session, project_id=project.id, capability=_APPROVE
    )
    assert member.id not in recipients


def test_an_unheld_capability_yields_nobody(db_session: Session, project: Project) -> None:
    """A capability no built-in role holds must not fall back to everyone."""
    recipients = project_principals_with_capability(
        db_session,
        project_id=project.id,
        capability="not.a.real.capability",
    )
    assert recipients == set()


def test_a_missing_project_yields_nobody(db_session: Session) -> None:
    assert (
        project_principals_with_capability(db_session, project_id=uuid.uuid4(), capability=_APPROVE)
        == set()
    )


def test_the_owner_is_a_recipient_on_a_project_with_no_grants_at_all(
    db_session: Session, project: Project
) -> None:
    """The regression that shipped and had to be fixed, pinned.

    The owner holds every project capability through the resolver rather than
    through a grant row. When the role lookup was narrowed to "roles this project's
    own grants reference", a project with no memberships produced an empty role set
    and the early return skipped the owner as well -- so an approval on such a
    project notified nobody.

    No test covered it because every other case in this file creates a membership
    first. That is the shape worth remembering: the fix was bounded correctly for
    grant-derived recipients and wrong for the one recipient that is not
    grant-derived.
    """
    assert not db_session.exec(
        select(ProjectMember).where(col(ProjectMember.project_id) == project.id)
    ).all(), "fixture changed: this test needs a project with no membership rows"

    recipients = project_principals_with_capability(
        db_session, project_id=project.id, capability=_APPROVE
    )

    assert project.owner_id in recipients


def test_the_owner_is_not_notified_for_a_capability_no_principal_can_hold(
    db_session: Session, project: Project
) -> None:
    """The other half, so the fix above cannot become "always notify the owner".

    An owner holds exactly ``PROJECT_SCOPED_CAPABILITIES``. A name outside it is
    held by nobody, and answering otherwise would make this function's contract
    "whatever was passed" instead of "who actually holds it".
    """
    assert (
        project_principals_with_capability(
            db_session, project_id=project.id, capability="not.a.real.capability"
        )
        == set()
    )
