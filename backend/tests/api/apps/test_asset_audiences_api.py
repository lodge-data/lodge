"""Canonical sharing closes the existing asset surfaces and retires the old API."""

import uuid

import pytest
from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.access.users import User
from backend.models.pipelines import ManagedPipelineDefinition, ManagedPipelineRun
from backend.models.project_branches import ProjectBranch
from backend.models.workspaces.network import NetworkWorkspace
from backend.modules.notifications.access import RecipientAccess
from backend.modules.project_branches.copy_on_write import ensure_working_copy
from backend.tests.support.asset_sharing_api import (
    app as _app,
)
from backend.tests.support.asset_sharing_api import (
    authenticate as _authenticate,
)
from backend.tests.support.asset_sharing_api import (
    member as _member,
)
from backend.tests.support.asset_sharing_api import (
    recipient,
    restrict,
    update,
)
from backend.tests.support.database_roles import owner_role

pytestmark = pytest.mark.integration


def test_old_audience_management_routes_are_retired(client, db_session, project, admin_user):
    app = _app(db_session, project)
    app_id = app.id
    _authenticate(client, admin_user)
    old = f"/api/assets/app_workspace/{app_id}/audience"
    assert client.get(old).status_code == 404
    assert client.get(f"{old}/options?principal_kind=user").status_code == 404
    assert client.put(old, json={"restricted": True, "grants": []}).status_code == 404


def test_restricted_app_is_absent_from_detail_gallery_counts_and_facets(
    client, db_session, project, normal_user, admin_user
):
    app = _app(db_session, project)
    app_id = app.id
    _member(db_session, project, normal_user)
    _authenticate(client, admin_user)
    restrict(client, db_session, project, "app_workspace", app_id)
    _authenticate(client, normal_user)
    assert client.get(f"/api/app-workspaces/{app_id}").status_code == 404
    listing = client.get(f"/api/projects/{project.id}/workspace").json()
    assert listing["total"] == 0 and listing["assets"] == []
    assert next(x for x in listing["facets"] if x["kind"] == "app_workspace")["count"] == 0
    _authenticate(client, admin_user)
    assert client.get(f"/api/app-workspaces/{app_id}").status_code == 404


def test_user_grant_restores_visibility_without_elevating_role_capabilities(
    client, db_session, project, normal_user, admin_user
):
    app = _app(db_session, project)
    app_id = app.id
    _member(db_session, project, normal_user)
    _authenticate(client, admin_user)
    result = restrict(
        client, db_session, project, "app_workspace", app_id, [recipient(normal_user)]
    )
    assert result.json()["recipients"][0]["label"] == normal_user.display_name
    _authenticate(client, normal_user)
    assert client.get(f"/api/app-workspaces/{app_id}").status_code == 200
    assert (
        client.patch(
            f"/api/app-workspaces/{app_id}",
            json={"name": "Forbidden rename", "expected_revision": 1},
        ).status_code
        == 404
    )


def test_sharing_rejects_principal_from_another_tenant(client, db_session, project, admin_user):
    outsider = User(email=f"outside-{uuid.uuid4()}@example.test", display_name="Other organization")
    db_session.add(outsider)
    db_session.commit()
    app = _app(db_session, project)
    app_id = app.id
    _authenticate(client, admin_user)
    rejected = db_session.begin_nested()
    try:
        assert (
            update(client, project, "app_workspace", app_id, [recipient(outsider)]).status_code
            == 403
        )
    finally:
        # Real request sessions roll back on exit; this fixture deliberately
        # reuses one outer session, so isolate the denied SQL in a savepoint.
        rejected.rollback()
    state = client.get(f"/api/projects/{project.id}/assets/app_workspace/{app_id}/sharing")
    assert state.status_code == 200 and not state.json()["restricted"]


def test_project_admin_has_no_implicit_content_clearance(
    client, db_session, project, normal_user, admin_user
):
    app = _app(db_session, project)
    app_id = app.id
    _member(db_session, project, normal_user, "admin")
    _authenticate(client, admin_user)
    restrict(client, db_session, project, "app_workspace", app_id)
    for user in (normal_user, admin_user):
        _authenticate(client, user)
        assert client.get(f"/api/app-workspaces/{app_id}").status_code == 404
        denied = db_session.begin_nested()
        try:
            assert (
                client.get(
                    f"/api/projects/{project.id}/assets/app_workspace/{app_id}/sharing"
                ).status_code
                == 403
            )
        finally:
            denied.rollback()


def test_network_workspace_sharing_is_enforced_by_kind_specific_routes(
    client, db_session, project, normal_user, admin_user
):
    workspace = NetworkWorkspace(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Restricted network",
        source_type="entities",
        settings_json={},
    )
    db_session.add(workspace)
    db_session.commit()
    workspace_id = workspace.id
    _member(db_session, project, normal_user)
    _authenticate(client, admin_user)
    restrict(client, db_session, project, "network_workspace", workspace_id)
    _authenticate(client, normal_user)
    assert client.get(f"/api/network/workspaces/{workspace_id}").status_code == 404
    listing = client.get("/api/network/workspaces", params={"project_id": str(project.id)})
    assert listing.status_code == 200 and listing.json() == []


def test_real_branch_working_copy_inherits_main_sharing(
    client, db_session, project, normal_user, admin_user
):
    app = _app(db_session, project)
    app_id = app.id
    _member(db_session, project, normal_user)
    with owner_role(db_session):
        branch = ProjectBranch(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="Restricted scenario",
            created_by=admin_user.id,
        )
        db_session.add(branch)
        db_session.flush()
        with selected_branch_scope(branch.id):
            copy = ensure_working_copy(
                db_session, app, resource_kind="app_workspace", display_name=app.name
            )
            working_id = copy.id
        db_session.commit()
    _authenticate(client, normal_user)
    assert (
        client.get(
            f"/api/app-workspaces/{working_id}", headers={"X-Lodge-Branch-Id": str(branch.id)}
        ).status_code
        == 200
    )
    _authenticate(client, admin_user)
    restrict(client, db_session, project, "app_workspace", app_id)
    _authenticate(client, normal_user)
    assert (
        client.get(
            f"/api/app-workspaces/{working_id}", headers={"X-Lodge-Branch-Id": str(branch.id)}
        ).status_code
        == 404
    )


def test_workflow_definition_and_run_share_the_canonical_parent_boundary(
    client, db_session, project, admin_user
):
    definition = ManagedPipelineDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Restricted workflow",
        workspace_kind="workflow_automation",
        owner_id=admin_user.id,
        created_by=admin_user.id,
        updated_by=admin_user.id,
    )
    db_session.add(definition)
    db_session.flush()
    run = ManagedPipelineRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        definition_id=definition.id,
        run_key=f"sharing-{uuid.uuid4()}",
        definition_version=1,
        trigger_reason="manual",
        actor_id=admin_user.id,
    )
    with owner_role(db_session):
        db_session.add(run)
        db_session.commit()
    definition_id, run_id = definition.id, run.id
    _authenticate(client, admin_user)
    assert client.get(f"/api/admin/pipelines/definitions/{definition_id}").status_code == 200
    assert client.get(f"/api/admin/pipelines/runs/{run_id}").status_code == 200
    health = f"/api/projects/{project.id}/activity/run-health"
    assert str(definition_id) in {
        item["id"] for item in client.get(f"{health}/pipelines").json()["items"]
    }
    assert str(run_id) in {item["id"] for item in client.get(f"{health}/runs").json()["items"]}
    restrict(client, db_session, project, "workflow_automation", definition_id)
    assert client.get(f"/api/admin/pipelines/definitions/{definition_id}").status_code == 404
    assert client.get(f"/api/admin/pipelines/runs/{run_id}").status_code == 404
    assert str(definition_id) not in {
        item["id"] for item in client.get(f"{health}/pipelines").json()["items"]
    }
    assert str(run_id) not in {item["id"] for item in client.get(f"{health}/runs").json()["items"]}


def test_restricted_workspace_is_closed_across_generic_asset_surfaces(
    client, db_session, project, normal_user, admin_user
):
    app = _app(db_session, project)
    app_id = app.id
    _member(db_session, project, normal_user, "editor")
    _authenticate(client, normal_user)
    assert client.put(f"/api/users/me/bookmarks/app_workspace/{app_id}", json={}).status_code == 200
    assert (
        client.post(
            f"/api/projects/{project.id}/pins",
            json={"asset_kind": "app_workspace", "asset_id": str(app_id)},
        ).status_code
        == 201
    )
    assert (
        client.post(
            f"/api/projects/{project.id}/tags",
            json={"asset_kind": "app_workspace", "asset_id": str(app_id), "label": "restricted"},
        ).status_code
        == 201
    )
    assert (
        client.put(
            f"/api/projects/{project.id}/notes",
            json={"asset_kind": "app_workspace", "asset_id": str(app_id), "body": "Operating note"},
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"/api/assets/app_workspace/{app_id}/comments", json={"body": "Operating comment"}
        ).status_code
        == 201
    )
    _authenticate(client, admin_user)
    restrict(client, db_session, project, "app_workspace", app_id)
    _authenticate(client, normal_user)
    denied = (
        client.get(f"/api/assets/app_workspace/{app_id}/activity"),
        client.get(f"/api/assets/app_workspace/{app_id}/comments"),
        client.get(f"/api/assets/app_workspace/{app_id}/lineage"),
        client.get(f"/api/assets/app_workspace/{app_id}/lineage-bundle.zip"),
        client.get(
            f"/api/projects/{project.id}/notes",
            params={"asset_kind": "app_workspace", "asset_id": str(app_id)},
        ),
        client.post(
            "/api/realtime/sessions",
            json={"asset_kind": "app_workspace", "asset_id": str(app_id), "mode": "read"},
        ),
        client.post(
            "/api/research/conversations/from-workspace",
            json={"workspace_kind": "app", "workspace_id": str(app_id)},
        ),
        client.post(
            f"/api/workspaces/app/{app_id}/materialize",
            json={"target_asset_kind": "app_workspace", "target_mode": "create_asset"},
        ),
    )
    assert [r.status_code for r in denied] == [404] * len(denied)
    listings = {
        "bookmarks": client.get("/api/users/me/bookmarks").json(),
        "pins": client.get(f"/api/projects/{project.id}/pins").json(),
        "descriptors": client.get(f"/api/projects/{project.id}/pins/descriptors").json(),
        "tags": client.get(f"/api/projects/{project.id}/tags").json(),
    }
    assert listings == {name: [] for name in listings}
    _authenticate(client, admin_user)
    assert client.get(f"/api/app-workspaces/{app_id}").status_code == 404


def test_bulk_tag_mutations_cannot_reach_hidden_assets(
    client, db_session, project, normal_user, admin_user
):
    visible, restricted = _app(db_session, project), _app(db_session, project)
    restricted_id = restricted.id
    _member(db_session, project, normal_user, "editor")
    _authenticate(client, normal_user)
    for app in (visible, restricted):
        assert (
            client.post(
                f"/api/projects/{project.id}/tags",
                json={"asset_kind": "app_workspace", "asset_id": str(app.id), "label": "retire-me"},
            ).status_code
            == 201
        )
    _authenticate(client, admin_user)
    restrict(client, db_session, project, "app_workspace", restricted_id, [recipient(admin_user)])
    _authenticate(client, normal_user)
    deleted = client.post(
        f"/api/projects/{project.id}/tags/labels/delete", json={"label": "retire-me"}
    )
    assert deleted.status_code == 200 and deleted.json()["deleted_count"] == 1
    _authenticate(client, admin_user)
    client.headers["X-Tenant-Id"] = str(project.tenant_id)
    remaining = client.get(f"/api/projects/{project.id}/tags").json()
    assert [(x["asset_id"], x["label"]) for x in remaining] == [(str(restricted_id), "retire-me")]


def test_notification_authority_uses_each_recipients_current_canonical_access(
    client, db_session, project, normal_user, admin_user
):
    app = _app(db_session, project)
    app_id = app.id
    excluded = User(
        email=f"excluded-{uuid.uuid4()}@example.test", display_name="Excluded recipient"
    )
    db_session.add(excluded)
    db_session.flush()
    _member(db_session, project, normal_user)
    _member(db_session, project, excluded)
    _authenticate(client, admin_user)
    restrict(client, db_session, project, "app_workspace", app_id, [recipient(normal_user)])
    allowed = set()
    for person in (normal_user, excluded):
        with (
            tenant_scope(project.tenant_id),
            principal_scope(AccessPrincipal("user", str(person.id))),
            Session(
                bind=db_session.get_bind(), join_transaction_mode="create_savepoint"
            ) as session,
        ):
            if RecipientAccess(session, person.id).asset_allowed(
                project.id, "app_workspace", app_id
            ):
                allowed.add(person.id)
    assert allowed == {normal_user.id}
