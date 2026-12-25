"""Account creation and project grants share authorization and a transaction."""

import uuid

import pytest
from sqlmodel import select

from backend.models.access.users import User
from backend.models.events.domain_events import DomainEvent
from backend.models.projects.members import ProjectMember
from backend.models.projects.projects import Project

pytestmark = pytest.mark.integration


def _role(client, project):
    response = client.get(f"/api/projects/{project.id}/members")
    assert response.status_code == 200, response.text
    return next(r["id"] for r in response.json()["role_options"] if r["name"] == "Viewer")


def test_invite_grants_multiple_projects(admin_client, db_session, project, admin_user):
    other = Project(name="Other", owner_id=admin_user.id, tenant_id=project.tenant_id)
    db_session.add(other)
    db_session.commit()
    email = f"invite-{uuid.uuid4()}@example.com"
    grants = [
        {"project_id": str(p.id), "role_id": _role(admin_client, p)} for p in (project, other)
    ]
    response = admin_client.post(
        "/api/admin/users",
        json={
            "email": email,
            "display_name": "Invite",
            "tenant_id": str(project.tenant_id),
            "projects": grants,
        },
    )
    assert response.status_code == 201, response.text
    user_id = uuid.UUID(response.json()["id"])
    rows = db_session.exec(select(ProjectMember).where(ProjectMember.user_id == user_id)).all()
    assert {str(row.project_id): str(row.role_id) for row in rows} == {
        g["project_id"]: g["role_id"] for g in grants
    }
    events = db_session.exec(
        select(DomainEvent).where(DomainEvent.verb == "project.member.added")
    ).all()
    assert {
        event.project_id for event in events if event.payload.get("user_id") == str(user_id)
    } == {project.id, other.id}


def test_invalid_grant_does_not_create_user(admin_client, db_session, project):
    email = f"invite-{uuid.uuid4()}@example.com"
    response = admin_client.post(
        "/api/admin/users",
        json={
            "email": email,
            "display_name": "Invite",
            "tenant_id": str(project.tenant_id),
            "projects": [
                {"project_id": str(project.id), "role_id": _role(admin_client, project)},
                {"project_id": str(uuid.uuid4()), "role_id": str(uuid.uuid4())},
            ],
        },
    )
    assert response.status_code == 404, response.text
    assert db_session.exec(select(User).where(User.email == email)).first() is None


def test_cross_tenant_project_rejected(admin_client, db_session, project):
    from backend.tests.api.access.test_admin_users_tenant_binding import _make_tenant

    tenant = _make_tenant(db_session, f"Other {uuid.uuid4().hex[:6]}")
    email = f"invite-{uuid.uuid4()}@example.com"
    response = admin_client.post(
        "/api/admin/users",
        json={
            "email": email,
            "display_name": "Invite",
            "tenant_id": str(tenant.id),
            "projects": [{"project_id": str(project.id), "role_id": _role(admin_client, project)}],
        },
    )
    assert response.status_code == 400, response.text
    assert db_session.exec(select(User).where(User.email == email)).first() is None


def test_user_manager_cannot_grant_project_without_authority(client, db_session, project):
    from backend.tests.api.access.test_admin_access_by_grant import _as, _grant, _user

    actor = _user(
        db_session,
        email=f"manager-{uuid.uuid4()}@example.com",
        tenant_id=project.tenant_id,
        is_admin=False,
    )
    _grant(db_session, actor, ["tenant.user.manage"])
    email = f"invite-{uuid.uuid4()}@example.com"
    response = _as(client, actor).post(
        "/api/admin/users",
        json={
            "email": email,
            "display_name": "Invite",
            "projects": [{"project_id": str(project.id), "role_id": str(uuid.uuid4())}],
        },
    )
    assert response.status_code == 404, response.text
    assert db_session.exec(select(User).where(User.email == email)).first() is None


def test_user_manager_cannot_grant_role_above_own_authority(client, db_session, project):
    from backend.core.authz.capabilities import KNOWN_CAPABILITIES
    from backend.modules.permissions import add_member_with_role_id, role_definitions
    from backend.tests.api.access.test_admin_access_by_grant import _as, _grant, _user

    actor = _user(
        db_session,
        email=f"manager-{uuid.uuid4()}@example.com",
        tenant_id=project.tenant_id,
        is_admin=False,
    )
    _grant(db_session, actor, ["tenant.user.manage"])
    role = role_definitions.create_role(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        scope="project",
        key="invite_manager",
        name="Invite manager",
        capabilities=["project.read", "project.member.manage"],
        actor_capabilities=KNOWN_CAPABILITIES,
    )
    add_member_with_role_id(db_session, project_id=project.id, user_id=actor.id, role_id=role.id)
    admin_role = role_definitions.get_builtin_role(db_session, "admin", tenant_id=project.tenant_id)
    assert admin_role is not None
    db_session.commit()
    email = f"invite-{uuid.uuid4()}@example.com"
    response = _as(client, actor).post(
        "/api/admin/users",
        json={
            "email": email,
            "display_name": "Invite",
            "projects": [{"project_id": str(project.id), "role_id": str(admin_role.id)}],
        },
    )
    assert response.status_code == 403, response.text
    assert db_session.exec(select(User).where(User.email == email)).first() is None


def test_failure_after_grant_rolls_back_user_and_membership(
    admin_client, db_session, project, monkeypatch
):
    import backend.api.admin_users.create as create

    role_id = _role(admin_client, project)
    email = f"invite-{uuid.uuid4()}@example.com"

    def fail_event(*args, **kwargs):
        raise RuntimeError("event failure")

    monkeypatch.setattr(create, "publish_and_persist", fail_event)
    with pytest.raises(RuntimeError, match="event failure"):
        admin_client.post(
            "/api/admin/users",
            json={
                "email": email,
                "display_name": "Invite",
                "tenant_id": str(project.tenant_id),
                "projects": [{"project_id": str(project.id), "role_id": role_id}],
            },
        )
    assert db_session.exec(select(User).where(User.email == email)).first() is None


def _group(db_session, tenant_id, name="Interns"):
    from backend.models.access.groups import Group

    group = Group(name=f"{name} {uuid.uuid4().hex[:6]}", tenant_id=tenant_id)
    db_session.add(group)
    db_session.commit()
    return group


def test_invite_joins_selected_groups(admin_client, db_session, project):
    from backend.models.access.groups import GroupMember

    first, second = _group(db_session, project.tenant_id), _group(db_session, project.tenant_id)
    email = f"invite-{uuid.uuid4()}@example.com"
    response = admin_client.post(
        "/api/admin/users",
        json={
            "email": email,
            "display_name": "Intern",
            "tenant_id": str(project.tenant_id),
            "group_ids": [str(first.id), str(second.id)],
        },
    )
    assert response.status_code == 201, response.text
    user_id = uuid.UUID(response.json()["id"])
    joined = db_session.exec(select(GroupMember).where(GroupMember.user_id == user_id)).all()
    assert {row.group_id for row in joined} == {first.id, second.id}


def test_group_in_another_tenant_rejects_the_whole_invite(admin_client, db_session, project):
    from backend.tests.api.access.test_admin_users_tenant_binding import _make_tenant

    tenant = _make_tenant(db_session, f"Other {uuid.uuid4().hex[:6]}")
    foreign = _group(db_session, tenant.id)
    email = f"invite-{uuid.uuid4()}@example.com"
    response = admin_client.post(
        "/api/admin/users",
        json={
            "email": email,
            "display_name": "Intern",
            "tenant_id": str(project.tenant_id),
            "group_ids": [str(foreign.id)],
        },
    )
    assert response.status_code in {400, 404}, response.text
    assert db_session.exec(select(User).where(User.email == email)).first() is None


def test_duplicate_group_is_rejected(admin_client, db_session, project):
    group = _group(db_session, project.tenant_id)
    email = f"invite-{uuid.uuid4()}@example.com"
    response = admin_client.post(
        "/api/admin/users",
        json={
            "email": email,
            "display_name": "Intern",
            "tenant_id": str(project.tenant_id),
            "group_ids": [str(group.id), str(group.id)],
        },
    )
    assert response.status_code == 400, response.text
    assert db_session.exec(select(User).where(User.email == email)).first() is None


def test_user_manager_cannot_seat_invitee_in_group_above_own_authority(client, db_session, project):
    from backend.models.access.groups import ProjectGroupMember
    from backend.modules.permissions import role_definitions
    from backend.tests.api.access.test_admin_access_by_grant import _as, _grant, _user

    actor = _user(
        db_session,
        email=f"manager-{uuid.uuid4()}@example.com",
        tenant_id=project.tenant_id,
        is_admin=False,
    )
    _grant(db_session, actor, ["tenant.user.manage"])
    group = _group(db_session, project.tenant_id)
    admin_role = role_definitions.get_builtin_role(db_session, "admin", tenant_id=project.tenant_id)
    assert admin_role is not None
    db_session.add(
        ProjectGroupMember(
            project_id=project.id,
            group_id=group.id,
            role_id=admin_role.id,
            tenant_id=project.tenant_id,
        )
    )
    db_session.commit()
    email = f"invite-{uuid.uuid4()}@example.com"
    response = _as(client, actor).post(
        "/api/admin/users",
        json={"email": email, "display_name": "Intern", "group_ids": [str(group.id)]},
    )
    assert response.status_code == 403, response.text
    assert db_session.exec(select(User).where(User.email == email)).first() is None


def test_system_admin_adds_an_existing_email_to_a_second_organization(
    admin_client, db_session, project
):
    from backend.models.access.users import TenantMembership
    from backend.tests.api.access.test_admin_users_tenant_binding import _make_tenant

    other = _make_tenant(db_session, f"Elsewhere {uuid.uuid4().hex[:6]}")
    email = f"taken-{uuid.uuid4().hex[:6]}@example.com"
    existing = User(email=email, display_name="Taken", tenant_id=other.id)
    db_session.add(existing)
    db_session.commit()
    response = admin_client.post(
        "/api/admin/users",
        json={"email": email, "display_name": "Taken", "tenant_id": str(project.tenant_id)},
    )
    # One account can belong to several organizations, so the invite joins the
    # existing account instead of being refused or creating a second one.
    assert response.status_code == 201, response.text
    assert response.json()["id"] == str(existing.id)
    assert response.json()["password_setup_path"] is None
    assert db_session.exec(select(User).where(User.email == email)).one().tenant_id == other.id
    memberships = db_session.exec(
        select(TenantMembership.tenant_id).where(TenantMembership.user_id == existing.id)
    ).all()
    assert set(memberships) == {other.id, project.tenant_id}
