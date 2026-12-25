"""Definition owners use the same active-person boundary as runtime execution.

Actorless runs act as the owner, so only a tenant administrator may name
somebody else as owner, and a behaviour edit by a non-owner moves ownership to
the editor.
"""

import uuid

import pytest
from sqlalchemy import text

from backend.core.authz.capabilities import KNOWN_CAPABILITIES
from backend.models.access.users import User
from backend.models.projects.members import ProjectMember
from backend.modules.permissions import role_definitions, tenant_roles
from backend.modules.permissions.role_lookup import role_id_for_key
from backend.tests.support.database_roles import owner_role

pytestmark = pytest.mark.integration


@pytest.mark.parametrize(
    ("administrator", "same_tenant", "active", "accepted"),
    [
        # A tenant-less global administrator lends authority only by owning a
        # pipeline themselves, never by another caller naming them.
        (True, False, True, False),
        (False, True, True, True),
        (False, False, True, False),
        (True, False, False, False),
    ],
)
def test_definition_owner_authority_is_consistent_at_create_and_update(
    admin_client,
    db_session,
    project,
    administrator,
    same_tenant,
    active,
    accepted,
):
    person = User(
        email=f"owner-{uuid.uuid4()}@example.test",
        display_name="Owner",
        tenant_id=project.tenant_id if same_tenant else None,
        is_admin=administrator,
        is_active=active,
    )
    with owner_role(db_session):
        db_session.add(person)
        db_session.flush()
        person_id = str(person.id)
    db_session.commit()
    payload = {
        "project_id": str(project.id),
        "name": f"Owned {uuid.uuid4()}",
        "nodes": [],
        "triggers": [],
        "owner_id": person_id,
    }
    created = admin_client.post("/api/admin/pipelines/definitions", json=payload)
    assert created.status_code == (201 if accepted else 422), created.text
    if not accepted:
        payload.pop("owner_id")
        created = admin_client.post("/api/admin/pipelines/definitions", json=payload)
        assert created.status_code == 201, created.text
    identifier = created.json()["id"]
    before = created.json()["active_version"]
    updated = admin_client.patch(
        f"/api/admin/pipelines/definitions/{identifier}", json={"owner_id": person_id}
    )
    assert updated.status_code == (200 if accepted else 422), updated.text
    if accepted:
        assert updated.json()["owner_id"] == person_id
        assert updated.json()["active_version"] == before + 1
        with owner_role(db_session):
            snapshots = db_session.execute(
                text(
                    "SELECT snapshot FROM managed_pipeline_definition_versions "
                    "WHERE definition_id=:id ORDER BY version DESC LIMIT 1"
                ),
                {"id": identifier},
            ).scalar_one()
        assert snapshots["owner_id"] == person_id


_SCHEDULE = [
    {
        "trigger_key": "nightly",
        "trigger_type": "interval",
        "display_name": "Nightly",
        "config": {"interval_minutes": 1440},
    }
]


def _pipeline_editor(db_session, user, project):
    """``user`` manages pipelines and edits this project, but administers nothing."""
    import backend.core.auth.tokens as tokens

    user.tenant_id = project.tenant_id
    db_session.add(user)
    role = role_definitions.create_role(
        db_session,
        tenant_id=project.tenant_id,
        key=f"pipeline_manager_{uuid.uuid4().hex[:8]}",
        name="Pipeline manager",
        scope="tenant",
        capabilities=["tenant.pipeline.manage"],
        actor_capabilities=KNOWN_CAPABILITIES,
    )
    tenant_roles.grant_tenant_role(
        db_session,
        tenant_id=project.tenant_id,
        role_id=role.id,
        user_id=user.id,
        principal_kind="user",
    )
    db_session.add(
        ProjectMember(
            project_id=project.id,
            user_id=user.id,
            role_id=role_id_for_key(db_session, key="editor", tenant_id=None),
        )
    )
    db_session.commit()
    db_session.refresh(user)
    token = tokens.issue_token_pair(user).access_token
    return {"Authorization": f"Bearer {token}"}


def _owned_by_project_owner(admin_client, project):
    created = admin_client.post(
        "/api/admin/pipelines/definitions",
        json={"project_id": str(project.id), "name": f"Owned {uuid.uuid4()}", "nodes": []},
    )
    assert created.status_code == 201, created.text
    assert created.json()["owner_id"] == str(project.owner_id)
    return created.json()["id"]


def test_non_administrator_cannot_name_another_owner(
    admin_client, db_session, project, normal_user
):
    editor = _pipeline_editor(db_session, normal_user, project)
    payload = {"project_id": str(project.id), "name": f"Mine {uuid.uuid4()}", "nodes": []}
    lent = admin_client.post(
        "/api/admin/pipelines/definitions",
        json={**payload, "owner_id": str(project.owner_id)},
        headers=editor,
    )
    assert lent.status_code == 403, lent.text
    created = admin_client.post("/api/admin/pipelines/definitions", json=payload, headers=editor)
    assert created.status_code == 201, created.text
    assert created.json()["owner_id"] == str(normal_user.id)

    identifier = _owned_by_project_owner(admin_client, project)
    path = f"/api/admin/pipelines/definitions/{identifier}"
    for body in (
        {"owner_id": str(project.owner_id), "triggers": _SCHEDULE},
        {"owner_id": None},
    ):
        refused = admin_client.patch(path, json=body, headers=editor)
        assert refused.status_code == 403, refused.text
    current = admin_client.get(path)
    assert current.json()["owner_id"] == str(project.owner_id)
    assert "nightly" not in {trigger["trigger_key"] for trigger in current.json()["triggers"]}


def test_non_owner_behaviour_edit_takes_ownership(admin_client, db_session, project, normal_user):
    editor = _pipeline_editor(db_session, normal_user, project)
    identifier = _owned_by_project_owner(admin_client, project)
    path = f"/api/admin/pipelines/definitions/{identifier}"

    renamed = admin_client.patch(path, json={"description": "Clarified"}, headers=editor)
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["owner_id"] == str(project.owner_id)

    scheduled = admin_client.patch(path, json={"triggers": _SCHEDULE}, headers=editor)
    assert scheduled.status_code == 200, scheduled.text
    assert scheduled.json()["owner_id"] == str(normal_user.id)
    with owner_role(db_session):
        snapshot = db_session.execute(
            text(
                "SELECT snapshot FROM managed_pipeline_definition_versions "
                "WHERE definition_id=:id ORDER BY version DESC LIMIT 1"
            ),
            {"id": identifier},
        ).scalar_one()
    assert snapshot["owner_id"] == str(normal_user.id)


def test_owner_edits_keep_ownership_and_administrators_assign_it(
    admin_client, db_session, project, normal_user
):
    _pipeline_editor(db_session, normal_user, project)
    identifier = _owned_by_project_owner(admin_client, project)
    path = f"/api/admin/pipelines/definitions/{identifier}"

    own_edit = admin_client.patch(path, json={"triggers": _SCHEDULE})
    assert own_edit.status_code == 200, own_edit.text
    assert own_edit.json()["owner_id"] == str(project.owner_id)

    assigned = admin_client.patch(path, json={"owner_id": str(normal_user.id)})
    assert assigned.status_code == 200, assigned.text
    assert assigned.json()["owner_id"] == str(normal_user.id)

    kept = admin_client.patch(path, json={"owner_id": str(normal_user.id), "triggers": []})
    assert kept.status_code == 200, kept.text
    assert kept.json()["owner_id"] == str(normal_user.id)

    created = admin_client.post(
        "/api/admin/pipelines/definitions",
        json={
            "project_id": str(project.id),
            "name": f"Delegated {uuid.uuid4()}",
            "nodes": [],
            "owner_id": str(normal_user.id),
        },
    )
    assert created.status_code == 201, created.text
    assert created.json()["owner_id"] == str(normal_user.id)
