"""Published workflows use the same actor, policies, approvals and audit as Lodge."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import select

from backend.core.middleware.principal_context import AccessPrincipal
from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.knowledge.ontology_operations import (
    OntologyOperationEvent,
    OntologyOperationRun,
)
from backend.models.project_branches import ProjectBranch
from backend.modules.ontology.operations import create_operation_run, create_operation_type
from backend.modules.permissions.data_access.store import replace_principal_grants
from backend.modules.permissions.members import add_member, remove_member
from backend.tests.api.operations.test_public_app_operational_runtime import (
    _run,
    _task,
)
from backend.tests.api.operations.test_public_app_operational_runtime import (
    operational_project as operational_project,
)
from backend.tests.api.access.test_public_app_organization_access import (
    _credential,
    _lodge,
    _member,
    _organization_app,
)
from backend.tests.support.database_fixtures import DEFAULT_TEST_TENANT_ID
from backend.tests.support.guest_access import (
    define_dimension,
    owner_role,
    restrict_entity,
    restrict_operation,
)

pytestmark = pytest.mark.integration


@pytest.fixture
def app_actor(publisher, visitor, db_session, operational_project):
    publisher.headers["X-Tenant-Id"] = str(DEFAULT_TEST_TENANT_ID)
    workspace, link = _organization_app(publisher, operational_project, mode="link")
    user = _member(db_session)
    add_member(db_session, project_id=operational_project.id, user_id=user.id, role="editor")
    db_session.commit()
    headers = _credential(publisher, user, link, host="testserver")
    return workspace, link, user, headers


def _path(link, suffix=""):
    return f"/api/public-apps/{link}/ontology/operation-runs{suffix}"


def test_open_link_cache_separates_anonymous_and_personalized_reads(
    visitor,
    db_session,
    operational_project,
    app_actor,
):
    _, link, user, headers = app_actor
    _task(db_session, operational_project, "Open task")
    private = _task(db_session, operational_project, "Staff task")
    dimension = define_dimension(db_session, operational_project, "read_scope", ["staff"])
    restrict_entity(db_session, dimension, private.id, "staff")
    principal = AccessPrincipal("user", str(user.id))
    grant_source = uuid.uuid4()
    with owner_role(db_session):
        replace_principal_grants(
            db_session,
            operational_project.id,
            principal,
            source_kind="direct",
            source_id=grant_source,
            key_ids=[dimension.keys["staff"]],
        )
    db_session.commit()
    path = f"/api/public-apps/{link}/ontology/operational-runtime"
    anonymous = visitor.get(path)
    assert anonymous.status_code == 200, anonymous.text
    assert anonymous.json()["total"] == 1
    assert anonymous.headers["vary"] == "Authorization, Accept-Encoding"
    assert anonymous.headers["cache-control"].startswith("public,")
    personalized = visitor.get(
        path, headers={**headers, "If-None-Match": anonymous.headers["etag"]}
    )
    assert personalized.status_code == 200, personalized.text
    assert personalized.json()["total"] == 2
    assert personalized.headers["cache-control"] == "private, no-cache"
    assert personalized.headers["vary"] == "Authorization, Accept-Encoding"
    again = visitor.get(path, headers={"If-None-Match": anonymous.headers["etag"]})
    assert again.status_code == 304, again.text
    assert again.headers["vary"] == "Authorization, Accept-Encoding"
    with owner_role(db_session):
        replace_principal_grants(
            db_session,
            operational_project.id,
            principal,
            source_kind="direct",
            source_id=grant_source,
        )
    db_session.commit()
    revoked = visitor.get(
        path,
        headers={**headers, "If-None-Match": personalized.headers["etag"]},
    )
    assert revoked.status_code == 200, revoked.text
    assert revoked.json()["total"] == 1


def test_public_operation_transport_requires_app_bound_real_user(
    publisher,
    visitor,
    app_actor,
):
    _, link, user, _ = app_actor
    manifest = visitor.get(f"/api/public-apps/{link}").json()
    routes = manifest["operation_routes"]
    ontology_routes = [route for route in routes if route["path"].startswith("/ontology/")]
    assert len(ontology_routes) == 12
    assert len(routes) == 32
    assert all(route not in manifest["routes"] for route in routes)
    for headers in ({}, _lodge(user)):
        read = visitor.get(_path(link), headers=headers)
        assert read.status_code == 401, read.text
        write = visitor.post(
            _path(link),
            json={
                "operation_type_id": str(uuid.uuid4()),
                "target_entity_id": str(uuid.uuid4()),
            },
            headers=headers,
        )
        assert write.status_code == 401, write.text
        assert "no-store" in write.headers["cache-control"]


@pytest.mark.parametrize(
    "claimed",
    [
        {"proposed_by_kind": "system"},
        {"source_refs": [{"kind": "invented"}]},
    ],
)
def test_public_proposal_cannot_claim_automation_or_forge_source_evidence(
    visitor,
    db_session,
    operational_project,
    admin_user,
    app_actor,
    claimed,
):
    _, link, _, headers = app_actor
    target = _task(db_session, operational_project)
    operation = create_operation_type(
        db_session,
        project=operational_project,
        name="safe_proposal",
        display_name="Safe proposal",
        target_entity_type="review_task",
        approval_policy={"requires_approval": True},
        execution_adapter="noop",
        actor_id=admin_user.id,
    )
    db_session.commit()
    response = visitor.post(
        _path(link),
        headers=headers,
        json={
            "operation_type_id": str(operation.id),
            "target_entity_id": str(target.id),
            **claimed,
        },
    )
    assert response.status_code == 422, response.text
    assert response.headers.get("cache-control") == "no-store"
    assert visitor.get(_path(link), headers=headers).json() == []


def test_public_proposal_execution_records_actual_actor_and_pinned_app(
    visitor,
    db_session,
    operational_project,
    admin_user,
    app_actor,
):
    workspace, link, user, headers = app_actor
    target = _task(db_session, operational_project)
    operation = create_operation_type(
        db_session,
        project=operational_project,
        name="complete_review",
        display_name="Complete review",
        target_entity_type="review_task",
        approval_policy={
            "requires_approval": False,
            "allow_auto_execute": True,
            "required_role": "editor",
        },
        execution_adapter="noop",
        actor_id=admin_user.id,
    )
    db_session.commit()
    response = visitor.post(
        _path(link),
        json={
            "operation_type_id": str(operation.id),
            "target_entity_id": str(target.id),
            "execute": True,
        },
        params={"project_id": str(uuid.uuid4())},
        headers={
            **headers,
            "X-Lodge-App-Workspace-Id": str(uuid.uuid4()),
        },
    )
    assert response.status_code == 201, response.text
    run = response.json()
    assert run["status"] == "succeeded"
    assert run["proposed_by"] == run["executed_by"] == str(user.id)
    # The app's run history names the person who acted, never the app.
    assert run["executed_by_display_name"] == user.display_name
    assert run["project_id"] == str(operational_project.id)
    assert "no-store" in response.headers["cache-control"]
    events = visitor.get(_path(link, f"/{run['id']}/events"), headers=headers)
    assert events.status_code == 200, events.text
    created = next(event for event in events.json() if event["kind"] == "created")
    assert created["actor_user_id"] == str(user.id)
    assert {event["actor_display_name"] for event in events.json()} == {user.display_name}
    assert created["payload"] == {} and created["payload_withheld"]
    db_session.expire_all()
    stored = db_session.get(OntologyOperationEvent, uuid.UUID(created["id"]))
    assert stored.payload["app_workspace_id"] == workspace["id"]
    remove_member(db_session, project_id=operational_project.id, user_id=user.id)
    db_session.commit()
    denied = visitor.get(_path(link, f"/{run['id']}"), headers=headers)
    assert denied.status_code == 404, denied.text


def test_public_approval_keeps_normal_policy_and_audit(
    visitor,
    db_session,
    operational_project,
    admin_user,
    app_actor,
):
    workspace, link, user, headers = app_actor
    task = _task(db_session, operational_project)
    run = _run(db_session, operational_project, admin_user, task, "approve_review")
    response = visitor.post(_path(link, f"/{run.id}/approve"), headers=headers)
    assert response.status_code == 200, response.text
    assert response.json()["approved_by"] == str(user.id)
    assert response.json()["status"] == "approved"
    db_session.expire_all()
    events = db_session.exec(
        select(OntologyOperationEvent).where(
            OntologyOperationEvent.operation_run_id == run.id,
            OntologyOperationEvent.kind == "approved",
        )
    ).all()
    assert len(events) == 1
    assert events[0].actor_user_id == user.id
    assert events[0].payload["app_workspace_id"] == workspace["id"]


def test_native_review_uses_verified_run_tenant_and_actual_operator(
    publisher,
    visitor,
    db_session,
    operational_project,
    admin_user,
    app_actor,
):
    _, link, _, _ = app_actor
    assert admin_user.is_admin and admin_user.tenant_id is None
    target = _task(db_session, operational_project)
    run = _run(db_session, operational_project, admin_user, target, "native_review")
    credential = _credential(publisher, admin_user, link, host="testserver")
    scope = visitor.get(_path(link, f"/{run.id}"), headers=credential)
    assert scope.status_code == 200, scope.text
    record = scope.json()
    assert record["tenant_id"] == str(operational_project.tenant_id)
    assert record["project_id"] == str(operational_project.id)
    assert record["project_branch_id"] is None
    route = f"/api/ontology/operation-runs/{run.id}"
    native_headers = {"X-Tenant-Id": record["tenant_id"]}
    native = publisher.get(
        route, params={"project_id": record["project_id"]}, headers=native_headers
    )
    assert native.status_code == 200, native.text
    assert native.json()["id"] == record["id"]
    approved = publisher.post(route + "/approve", headers=native_headers)
    assert approved.status_code == 200, approved.text
    assert approved.json()["approved_by"] == str(admin_user.id)
    wrong = publisher.get(route, params={"project_id": str(uuid.uuid4())}, headers=native_headers)
    assert wrong.status_code == 404, wrong.text


@pytest.mark.parametrize("operation", ["write", "embed"])
def test_public_action_requires_record_write_and_release(
    visitor,
    db_session,
    operational_project,
    admin_user,
    app_actor,
    operation,
):
    _, link, _, headers = app_actor
    target = _task(db_session, operational_project)
    run = _run(db_session, operational_project, admin_user, target, "restricted_review")
    dimension = define_dimension(db_session, operational_project, "approval_scope", ["staff"])
    restrict_operation(db_session, dimension, "entity", target.id, operation, "staff")
    db_session.commit()
    response = visitor.post(_path(link, f"/{run.id}/approve"), headers=headers)
    assert response.status_code == 404, response.text


@pytest.mark.parametrize(
    "method,suffix,body",
    [
        ("GET", "", None),
        ("GET", "/events", None),
        ("POST", "/approve", None),
        ("POST", "/execute", None),
        ("POST", "/cancel", None),
        ("POST", "/request-revision", None),
        ("PATCH", "/parameters", {"parameters": {}}),
        ("PATCH", "/target-properties", {"properties": {}}),
    ],
)
def test_public_by_id_reads_and_actions_cannot_enter_branch(
    visitor,
    db_session,
    operational_project,
    admin_user,
    app_actor,
    method,
    suffix,
    body,
):
    _, link, _, headers = app_actor
    target = _task(db_session, operational_project)
    operation = create_operation_type(
        db_session,
        project=operational_project,
        name="branch_review",
        display_name="Branch review",
        target_entity_type="review_task",
        approval_policy={"requires_approval": True, "required_role": "editor"},
        execution_adapter="noop",
        actor_id=admin_user.id,
    )
    branch = ProjectBranch(
        tenant_id=operational_project.tenant_id,
        project_id=operational_project.id,
        name="Private draft",
        created_by=admin_user.id,
    )
    db_session.add(branch)
    db_session.commit()
    with project_branch_scope(branch.id):
        run = create_operation_run(
            db_session,
            operation_type=operation,
            target_entity=target,
            actor_id=admin_user.id,
            caller_capabilities=frozenset({"operation.run.propose"}),
        )
        db_session.commit()
        run_id = str(run.id)
    response = visitor.request(
        method, _path(link, f"/{run_id}{suffix}"), json=body, headers=headers
    )
    assert response.status_code == 404, response.text
    listed = visitor.get(_path(link), headers=headers)
    assert listed.status_code == 200, listed.text
    assert run_id not in {row["id"] for row in listed.json()}


def test_public_branch_run_with_inherited_main_target_stays_outside_publication(
    publisher, visitor, db_session, operational_project, admin_user, app_actor
):
    _, link, _, headers = app_actor
    project = operational_project
    target = _task(db_session, project, "Inherited Main target")
    target_id = target.id
    operation = create_operation_type(
        db_session,
        project=project,
        name="inherited_target_review",
        display_name="Inherited target review",
        target_entity_type="review_task",
        approval_policy={"requires_approval": True, "required_role": "editor"},
        execution_adapter="noop",
        actor_id=admin_user.id,
    )
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Private draft",
        created_by=admin_user.id,
    )
    db_session.add(branch)
    db_session.commit()
    branch_id = branch.id
    with project_branch_scope(branch_id):
        run = create_operation_run(
            db_session,
            operation_type=operation,
            target_entity=target,
            actor_id=admin_user.id,
            caller_capabilities=frozenset({"operation.run.propose"}),
        )
        # Older/inherited runs may retain a Main target. Preserve the valid
        # project/tenant FK while isolating run ownership from target scope.
        run.target_entity_id = target_id
        run.target_entity_ids = [str(target_id)]
        db_session.add(run)
        db_session.commit()
        run_id = run.id
    with owner_role(db_session):
        stored = db_session.exec(
            select(
                OntologyOperationRun.project_branch_id,
                OntologyOperationRun.target_entity_id,
                OntologyOperationRun.project_id,
                OntologyOperationRun.tenant_id,
            )
            .where(OntologyOperationRun.id == run_id)
            .execution_options(include_all_project_branches=True)
        ).one()
        assert stored == (branch_id, target_id, project.id, project.tenant_id)
    native = publisher.get(
        f"/api/ontology/operation-runs/{run_id}",
        params={"project_id": str(project.id)},
        headers={"X-Tenant-Id": str(project.tenant_id)},
    )
    assert native.status_code == 200, native.text
    visible = visitor.get(f"/api/public-apps/{link}/ontology/entities/{target_id}", headers=headers)
    assert visible.status_code == 200, visible.text
    assert visible.json()["id"] == str(target_id)
    for suffix in ("", "/events"):
        response = visitor.get(_path(link, f"/{run_id}{suffix}"), headers=headers)
        assert response.status_code == 404, response.text


@pytest.mark.parametrize("protect_current", [False, True])
def test_public_history_withholds_past_values_and_restricted_current_values(
    visitor,
    db_session,
    operational_project,
    admin_user,
    app_actor,
    protect_current,
):
    _, link, _, headers = app_actor
    target = _task(db_session, operational_project, salary="protected salary")
    run = _run(db_session, operational_project, admin_user, target, "salary_review")
    db_session.add(
        OntologyOperationEvent(
            tenant_id=operational_project.tenant_id,
            project_id=operational_project.id,
            operation_run_id=run.id,
            kind="failed",
            actor_user_id=admin_user.id,
            payload={"quoted_value": "protected salary"},
        )
    )
    if protect_current:
        dimension = define_dimension(db_session, operational_project, "salary_release", ["finance"])
        restrict_operation(
            db_session, dimension, "entity", target.id, "embed", "finance", property_name="salary"
        )
    else:
        target.properties = {"priority": "high"}
        db_session.add(target)
    db_session.commit()
    response = visitor.get(_path(link, f"/{run.id}/events"), headers=headers)
    assert response.status_code == 200, response.text
    assert "protected salary" not in response.text
    assert response.json() and all(row["payload_withheld"] for row in response.json())
