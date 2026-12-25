"""The Studio is a project tool; personal preferences never change its audience."""

from __future__ import annotations

import uuid

from sqlmodel import select

from backend.models.workspaces.ontology import OntologyWorkspace
from backend.models.workspaces.ontology_studio_views import OntologyStudioView
from backend.tests.support.http_fixtures import _create_user, _token_for


def test_project_identity_is_stable_and_legacy_rows_are_preserved(
    admin_client,
    db_session,
    project,
    admin_user,
    normal_user,
):
    own = OntologyWorkspace(
        project_id=project.id,
        tenant_id=project.tenant_id,
        name="My old view",
        created_by=admin_user.id,
        settings_json={"active_section": "schema"},
    )
    other = OntologyWorkspace(
        project_id=project.id,
        tenant_id=project.tenant_id,
        name="Another person's view",
        created_by=normal_user.id,
        settings_json={"private_filter": "private value"},
    )
    db_session.add_all([own, other])
    db_session.commit()
    for identifier in (project.id, own.id):
        response = admin_client.get(f"/api/ontology-workspaces/{identifier}")
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["id"] == str(project.id)
        assert body["name"] == "Data Map"
        assert body["settings_json"] == {"active_section": "schema"}
    listing = admin_client.get("/api/ontology-workspaces", params={"project_id": str(project.id)})
    assert [row["id"] for row in listing.json()] == [str(project.id)]
    db_session.expire_all()
    assert db_session.get(OntologyWorkspace, own.id).name == "My old view"
    assert db_session.get(OntologyWorkspace, other.id).settings_json == {
        "private_filter": "private value"
    }


def test_preferences_are_private_and_do_not_create_a_shared_asset(
    admin_client,
    db_session,
    project,
    admin_user,
):
    path = f"/api/ontology-workspaces/{project.id}"
    response = admin_client.patch(path, json={"settings_json": {"active_section": "schema"}})
    assert response.status_code == 200, response.text
    assert response.json()["settings_json"] == {"active_section": "schema"}
    another = _create_user(db_session, email="other-admin@test.local", is_admin=True)
    admin_client.headers["Authorization"] = f"Bearer {_token_for(another)}"
    assert admin_client.get(path).json()["settings_json"] == {}
    response = admin_client.patch(path, json={"settings_json": {"active_section": "resolution"}})
    assert response.status_code == 200, response.text
    admin_client.headers["Authorization"] = f"Bearer {_token_for(admin_user)}"
    assert admin_client.get(path).json()["settings_json"] == {"active_section": "schema"}
    assert (
        db_session.exec(
            select(OntologyWorkspace).where(OntologyWorkspace.project_id == project.id)
        ).all()
        == []
    )
    # No registry/gallery entry or Library placement is minted by preference writes.
    from backend.modules.assets import AssetKind, get_kind

    assert not get_kind(AssetKind.ONTOLOGY_WORKSPACE).gallery_visible
    assert not get_kind(AssetKind.ONTOLOGY_STUDIO).gallery_visible


def test_file_mutations_cannot_create_a_private_studio(
    admin_client, db_session, project, admin_user
):
    legacy = OntologyWorkspace(
        project_id=project.id,
        tenant_id=project.tenant_id,
        name="Legacy",
        created_by=admin_user.id,
    )
    db_session.add(legacy)
    db_session.commit()
    root = f"/api/projects/{project.id}"
    response = admin_client.put(
        f"{root}/assets/ontology_workspace/{legacy.id}/sharing",
        json={"expected_revision": "0" * 64, "restricted": True, "recipients": []},
    )
    assert response.status_code == 422
    response = admin_client.post(
        f"{root}/library/transfers",
        json={"operation": "copy", "items": [{"type": "ontology_workspace", "id": str(legacy.id)}]},
    )
    assert response.status_code == 422, response.text
    assert (
        admin_client.post(f"/api/assets/ontology_workspace/{legacy.id}/archive").status_code == 405
    )
    response = admin_client.post(
        f"{root}/library/move/preview",
        json={
            "items": [{"type": "ontology_workspace", "id": str(legacy.id)}],
            "destination_id": str(uuid.uuid4()),
        },
    )
    assert response.status_code in (404, 422), response.text
    db_session.expire_all()
    assert db_session.get(OntologyWorkspace, legacy.id).archived_at is None


def test_legacy_and_project_links_focus_the_same_tab(admin_client, db_session, project, admin_user):
    legacy = OntologyWorkspace(
        project_id=project.id,
        tenant_id=project.tenant_id,
        name="Legacy",
        created_by=admin_user.id,
    )
    db_session.add(legacy)
    db_session.commit()
    conversation = admin_client.post(
        "/api/research/conversations",
        json={"project_id": str(project.id)},
    )
    assert conversation.status_code == 200, conversation.text
    path = f"/api/research/conversations/{conversation.json()['id']}/tabs"
    opened = admin_client.post(
        path, json={"workspace_kind": "ontology", "workspace_id": str(legacy.id)}
    )
    assert opened.status_code == 201, opened.text
    again = admin_client.post(
        path, json={"workspace_kind": "ontology", "workspace_id": str(project.id)}
    )
    assert again.status_code == 201, again.text
    assert len(again.json()["tabs"]) == 1
    assert again.json()["tabs"][0]["id"] == opened.json()["tabs"][0]["id"]
    assert again.json()["tabs"][0]["workspace_id"] == str(project.id)


def test_native_preferences_are_owner_and_tenant_scoped(
    admin_client,
    db_session,
    project,
    admin_user,
    normal_user,
    engine,
):
    import pytest
    from sqlalchemy.exc import DBAPIError
    from sqlmodel import Session

    from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
    from backend.core.middleware.tenant_context import tenant_scope
    from backend.models.project_branches import ProjectBranch

    forged_branch = ProjectBranch(
        project_id=project.id,
        tenant_id=project.tenant_id,
        name="Forged owner test",
        created_by=admin_user.id,
    )
    db_session.add(forged_branch)
    db_session.commit()
    response = admin_client.patch(
        f"/api/ontology-workspaces/{project.id}",
        json={"settings_json": {"filter": "private"}},
    )
    assert response.status_code == 200, response.text
    with principal_scope(AccessPrincipal("user", str(normal_user.id))):
        with Session(engine) as reader:
            assert reader.exec(select(OntologyStudioView)).all() == []
            reader.add(
                OntologyStudioView(
                    project_id=project.id,
                    tenant_id=project.tenant_id,
                    user_id=admin_user.id,
                    branch_id=forged_branch.id,
                    settings_json={"filter": "forged"},
                )
            )
            with pytest.raises(DBAPIError):
                reader.flush()
            reader.rollback()
    with principal_scope(AccessPrincipal("user", str(admin_user.id), system_admin=True)):
        with tenant_scope(uuid.uuid4()), Session(engine) as reader:
            assert reader.exec(select(OntologyStudioView)).all() == []


def test_project_studio_cannot_be_exported_as_a_file(admin_client, project):
    response = admin_client.get(f"/api/assets/ontology_studio/{project.id}/lineage-bundle.zip")
    assert response.status_code == 405, response.text


def test_project_studio_lineage_requires_project_capability(user_client, project):
    response = user_client.get(f"/api/assets/ontology_studio/{project.id}/lineage")
    assert response.status_code == 404, response.text


def test_view_preferences_follow_the_selected_branch(
    db_session,
    project,
    admin_user,
):
    from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
    from backend.core.ontology.branch_scope import project_branch_scope
    from backend.models.project_branches import ProjectBranch
    from backend.modules.ontology.studio import save_private_view, studio_view
    from backend.tests.core.agent.workspace_build_tool_test_helpers import auth_user

    branch = ProjectBranch(
        project_id=project.id,
        tenant_id=project.tenant_id,
        name="Personal view test",
        created_by=admin_user.id,
    )
    db_session.add(branch)
    db_session.commit()
    user = auth_user(admin_user)
    with principal_scope(AccessPrincipal("user", str(admin_user.id), system_admin=True)):
        save_private_view(db_session, project.id, user, {"active_section": "schema"})
        db_session.commit()
        with project_branch_scope(branch.id):
            save_private_view(db_session, project.id, user, {"active_section": "resolution"})
            db_session.commit()
            view = studio_view(db_session, project.id, user)
            assert view.id == project.id
            assert view.project_branch_id == branch.id
            assert view.settings_json == {"active_section": "resolution"}
        assert studio_view(db_session, project.id, user).settings_json == {
            "active_section": "schema"
        }


def test_foreign_project_branch_is_refused(admin_client, db_session, project, admin_user):
    from backend.models.project_branches import ProjectBranch
    from backend.models.projects.projects import Project

    other = Project(name="Other project", tenant_id=project.tenant_id, owner_id=admin_user.id)
    db_session.add(other)
    db_session.commit()
    branch = ProjectBranch(
        project_id=other.id,
        tenant_id=other.tenant_id,
        name="Foreign branch",
        created_by=admin_user.id,
    )
    db_session.add(branch)
    db_session.commit()
    response = admin_client.get(
        f"/api/ontology-workspaces/{project.id}", headers={"X-Lodge-Branch-Id": str(branch.id)}
    )
    assert response.status_code == 404, response.text


def test_api_keys_do_not_read_or_overwrite_personal_preferences(db_session, project, admin_user):
    import pytest
    from fastapi import HTTPException

    from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
    from backend.modules.ontology.studio import save_private_view, studio_view
    from backend.tests.core.agent.workspace_build_tool_test_helpers import auth_user

    user = auth_user(admin_user)
    key = user.model_copy(update={"api_key_id": uuid.uuid4(), "granted_project_ids": [project.id]})
    with principal_scope(AccessPrincipal("user", str(admin_user.id), system_admin=True)):
        save_private_view(db_session, project.id, user, {"filter": "personal"})
        db_session.commit()
        assert studio_view(db_session, project.id, key).settings_json == {}
        with pytest.raises(HTTPException) as refused:
            save_private_view(db_session, project.id, key, {"filter": "overwrite"})
        assert refused.value.status_code == 422
        assert studio_view(db_session, project.id, user).settings_json == {"filter": "personal"}


def test_legacy_duplicate_tabs_keep_position_and_active_identity(
    admin_client, db_session, project, admin_user
):
    from backend.models.communications.conversations import Conversation, ConversationWorkspaceTab

    legacy = OntologyWorkspace(
        project_id=project.id, tenant_id=project.tenant_id, name="Legacy", created_by=admin_user.id
    )
    db_session.add(legacy)
    db_session.commit()
    created = admin_client.post("/api/research/conversations", json={"project_id": str(project.id)})
    assert created.status_code == 200
    conversation_id = uuid.UUID(created.json()["id"])
    keeper = ConversationWorkspaceTab(
        conversation_id=conversation_id,
        workspace_kind="ontology",
        workspace_id=legacy.id,
        position=0,
    )
    duplicate = ConversationWorkspaceTab(
        conversation_id=conversation_id,
        workspace_kind="ontology",
        workspace_id=project.id,
        position=1,
    )
    db_session.add_all([keeper, duplicate])
    db_session.flush()
    conv = db_session.get(Conversation, conversation_id)
    conv.active_tab_id = duplicate.id
    db_session.add(conv)
    db_session.commit()
    result = admin_client.post(
        f"/api/research/conversations/{conversation_id}/tabs",
        json={"workspace_kind": "ontology", "workspace_id": str(project.id), "set_active": False},
    )
    assert result.status_code == 201, result.text
    assert [tab["id"] for tab in result.json()["tabs"]] == [str(keeper.id), str(duplicate.id)]
    assert all(tab["workspace_id"] == str(project.id) for tab in result.json()["tabs"])
    assert result.json()["active_tab_id"] == str(duplicate.id)

    created = admin_client.post(
        f"/api/research/conversations/{conversation_id}/tabs",
        json={"workspace_kind": "ontology", "workspace_id": str(project.id), "new_tab": True},
    )
    assert created.status_code == 201, created.text
    tabs = created.json()["tabs"]
    assert len(tabs) == 3
    assert len({tab["id"] for tab in tabs}) == 3
    assert created.json()["active_tab_id"] == tabs[-1]["id"]


def test_no_principal_cannot_read_personal_preferences(admin_client, project, owner_engine):
    response = admin_client.patch(
        f"/api/ontology-workspaces/{project.id}", json={"settings_json": {"filter": "private"}}
    )
    assert response.status_code == 200
    with owner_engine.connect() as connection:
        cursor = connection.connection.driver_connection.cursor()
        try:
            cursor.execute("SET LOCAL ROLE lodge_app")
            cursor.execute(
                "SELECT set_config('lodge.principal_kind','',true),"
                "set_config('lodge.principal_id','',true)"
            )
            cursor.execute("SELECT count(*) FROM public.ontology_studio_views")
            assert cursor.fetchone()[0] == 0
        finally:
            cursor.close()
            connection.rollback()


def test_narrow_workspace_reader_can_open_and_save_private_view_without_schema_permission(
    admin_client, db_session, project
):
    from backend.core.authz.capabilities import KNOWN_CAPABILITIES
    from backend.models.access.users import User
    from backend.models.projects.members import ProjectMember
    from backend.modules.permissions.role_definitions import create_role

    reader = User(
        tenant_id=project.tenant_id,
        email=f"view-reader-{uuid.uuid4().hex}@test.local",
        display_name="Studio reader",
        is_active=True,
    )
    db_session.add(reader)
    db_session.flush()
    role = create_role(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        key="studio_view_reader",
        name="Studio view reader",
        capabilities=["project.read", "asset.read.metadata", "ontology.workspace.read"],
        actor_capabilities=frozenset(KNOWN_CAPABILITIES),
    )
    db_session.add(
        ProjectMember(
            project_id=project.id, tenant_id=project.tenant_id, user_id=reader.id, role_id=role.id
        )
    )
    db_session.commit()
    admin_client.headers["Authorization"] = f"Bearer {_token_for(reader)}"
    path = f"/api/ontology-workspaces/{project.id}"
    response = admin_client.get(path)
    assert response.status_code == 200, response.text
    response = admin_client.get("/api/ontology-workspaces", params={"project_id": str(project.id)})
    assert response.status_code == 200, response.text
    response = admin_client.patch(path, json={"settings_json": {"filter": "my view"}})
    assert response.status_code == 200, response.text
    assert response.json()["settings_json"] == {"filter": "my view"}
    assert admin_client.get(path + "/validation").status_code == 404
