from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlmodel import Session

from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.core.ontology.branch_scope import project_branch_scope as branch_scope
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.modules.ontology.operations import (
    create_operation_run,
    create_operation_type,
)
from backend.tests.api.ontology.test_ontology_operations import (
    _seed_entity,
    _seed_peer_entity,
)

pytestmark = pytest.mark.integration


def test_ontology_operation_api_lifecycle(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    entity = _seed_entity(db_session, project)

    type_response = admin_client.post(
        "/api/ontology/operation-types",
        json={
            "project_id": str(project.id),
            "name": "draft_email",
            "display_name": "Draft email",
            "target_entity_type": "church",
            "parameter_schema": {
                "type": "object",
                "properties": {"subject": {"type": "string"}},
                "required": ["subject"],
            },
            "approval_policy": {"requires_approval": True, "required_role": "editor"},
            "resulting_state": "drafted",
            "execution_adapter": "noop",
        },
    )
    assert type_response.status_code == 201, type_response.text
    operation_type = type_response.json()

    run_response = admin_client.post(
        "/api/ontology/operation-runs",
        json={
            "operation_type_id": operation_type["id"],
            "target_entity_id": str(entity.id),
            "parameters": {"subject": "Print tour"},
            "source_refs": [{"kind": "test"}],
            "proposed_by_kind": "agent",
        },
    )
    assert run_response.status_code == 201, run_response.text
    run = run_response.json()
    assert run["status"] == "pending_approval"

    approved = admin_client.post(f"/api/ontology/operation-runs/{run['id']}/approve")
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "approved"

    executed = admin_client.post(f"/api/ontology/operation-runs/{run['id']}/execute")
    assert executed.status_code == 200, executed.text
    assert executed.json()["status"] == "succeeded"

    entity_operations = admin_client.get(f"/api/ontology/entities/{entity.id}/operations")
    assert entity_operations.status_code == 200, entity_operations.text
    body = entity_operations.json()
    assert [item["name"] for item in body["operation_types"]] == ["draft_email"]
    assert [item["id"] for item in body["runs"]] == [run["id"]]


def test_operation_runs_list_includes_display_context(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user,
) -> None:
    entity = _seed_entity(db_session, project)
    type_response = admin_client.post(
        "/api/ontology/operation-types",
        json={
            "project_id": str(project.id),
            "name": "send_message",
            "display_name": "Send message",
            "target_entity_type": "church",
            "approval_policy": {"requires_approval": True, "required_role": "editor"},
            "execution_adapter": "noop",
        },
    )
    assert type_response.status_code == 201, type_response.text
    run_response = admin_client.post(
        "/api/ontology/operation-runs",
        json={
            "operation_type_id": type_response.json()["id"],
            "target_entity_id": str(entity.id),
            "parameters": {"subject": "Introduction", "to": "contact@example.com"},
        },
    )
    assert run_response.status_code == 201, run_response.text

    listing = admin_client.get(
        f"/api/ontology/operation-runs?project_id={project.id}&status=pending_approval"
    )
    assert listing.status_code == 200, listing.text
    rows = listing.json()
    assert len(rows) == 1
    row = rows[0]
    assert row["operation_name"] == "send_message"
    assert row["operation_display_name"] == "Send message"
    assert row["target_entity_name"] == "Grace Church"
    assert row["proposed_by_display_name"] == admin_user.display_name
    assert row["parameters"] == {
        "subject": "Introduction",
        "to": "contact@example.com",
    }
    assert row["status"] == "pending_approval"


def test_branch_operation_queue_and_approval_are_exactly_scoped(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user,
) -> None:
    entity = _seed_entity(db_session, project)
    operation_type = create_operation_type(
        db_session,
        project=project,
        name="send_review",
        display_name="Send review",
        target_entity_type="church",
        approval_policy={"requires_approval": True, "required_role": "editor"},
        execution_adapter="noop",
        actor_id=admin_user.id,
    )
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Approval isolation",
        clock_at=datetime.now(timezone.utc),
    )
    db_session.add(branch)
    db_session.flush()
    pipeline_run_node_id = uuid.uuid4()
    with branch_scope(branch.id):
        run = create_operation_run(
            db_session,
            operation_type=operation_type,
            target_entity=entity,
            parameters={"subject": "Hello"},
            actor_id=admin_user.id,
            proposed_by_kind="managed_pipeline",
            managed_pipeline_run_id=branch.id,
            managed_pipeline_run_node_id=pipeline_run_node_id,
            caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
        )
        assert run.status == "pending_approval"
        assert run.project_branch_id == branch.id
        run_id = run.id
    db_session.commit()

    branch_headers = {"X-Lodge-Branch-Id": str(branch.id)}
    main_queue = admin_client.get(
        f"/api/ontology/operation-runs?project_id={project.id}&status=pending_approval"
    )
    assert main_queue.status_code == 200, main_queue.text
    assert main_queue.json() == []

    branch_queue = admin_client.get(
        f"/api/ontology/operation-runs?project_id={project.id}&status=pending_approval",
        headers=branch_headers,
    )
    assert branch_queue.status_code == 200, branch_queue.text
    assert [row["id"] for row in branch_queue.json()] == [str(run_id)]

    missing = admin_client.get(
        f"/api/ontology/operation-runs/for-pipeline-run?project_id={project.id}"
    )
    assert missing.status_code == 422, missing.text

    by_node = admin_client.get(
        "/api/ontology/operation-runs/for-pipeline-run"
        f"?project_id={project.id}&managed_pipeline_run_node_id={pipeline_run_node_id}",
        headers=branch_headers,
    )
    assert by_node.status_code == 200, by_node.text
    rows = by_node.json()
    assert len(rows) == 1
    assert rows[0]["id"] == str(run_id)
    assert rows[0]["operation_display_name"] == "Send review"
    assert rows[0]["target_entity_name"] == "Grace Church"

    by_run = admin_client.get(
        "/api/ontology/operation-runs/for-pipeline-run"
        f"?project_id={project.id}&managed_pipeline_run_id={branch.id}",
        headers=branch_headers,
    )
    assert by_run.status_code == 200, by_run.text
    assert [item["id"] for item in by_run.json()] == [str(run_id)]

    approved = admin_client.post(
        f"/api/ontology/operation-runs/{run_id}/approve",
        headers=branch_headers,
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "approved"


def test_branch_operation_create_resolves_stable_main_target_after_copy(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user,
) -> None:
    entity = _seed_entity(db_session, project)
    operation_type = create_operation_type(
        db_session,
        project=project,
        name="refresh_ranking",
        display_name="Refresh ranking",
        target_entity_type="church",
        approval_policy={"requires_approval": True, "required_role": "editor"},
        execution_adapter="noop",
        actor_id=admin_user.id,
    )
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Stable operation target",
        clock_at=datetime.now(timezone.utc),
    )
    db_session.add(branch)
    db_session.commit()

    headers = {"X-Lodge-Branch-Id": str(branch.id)}
    payload = {
        "operation_type_id": str(operation_type.id),
        "target_entity_id": str(entity.id),
        "parameters": {},
        "proposed_by_kind": "user",
    }
    first = admin_client.post("/api/ontology/operation-runs", json=payload, headers=headers)
    assert first.status_code == 201, first.text
    first_target = first.json()["target_entity_id"]
    assert first_target != str(entity.id)

    approved = admin_client.post(
        f"/api/ontology/operation-runs/{first.json()['id']}/approve",
        headers=headers,
    )
    assert approved.status_code == 200, approved.text
    executed = admin_client.post(
        f"/api/ontology/operation-runs/{first.json()['id']}/execute",
        headers=headers,
    )
    assert executed.status_code == 200, executed.text
    assert executed.json()["status"] == "succeeded"

    # The UI still holds the stable Main id. The endpoint must follow the
    # branch change ledger to the existing working copy instead of returning
    # the misleading "operation type or target not found" response.
    second = admin_client.post("/api/ontology/operation-runs", json=payload, headers=headers)
    assert second.status_code == 201, second.text
    assert second.json()["target_entity_id"] == first_target


def test_pending_approval_count_is_exactly_branch_scoped(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user,
) -> None:
    entity = _seed_entity(db_session, project)
    operation_type = create_operation_type(
        db_session,
        project=project,
        name="send_review",
        display_name="Send review",
        target_entity_type="church",
        approval_policy={"requires_approval": True, "required_role": "editor"},
        execution_adapter="noop",
        actor_id=admin_user.id,
    )
    second_entity = _seed_peer_entity(db_session, project, "Second Church")
    for target in (entity, second_entity):
        create_operation_run(
            db_session,
            operation_type=operation_type,
            target_entity=target,
            actor_id=admin_user.id,
            proposed_by_kind="agent",
            caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
        )

    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Count isolation",
        clock_at=datetime.now(timezone.utc),
    )
    db_session.add(branch)
    db_session.flush()
    with branch_scope(branch.id):
        branch_approval = create_operation_run(
            db_session,
            operation_type=operation_type,
            target_entity=entity,
            actor_id=admin_user.id,
            proposed_by_kind="managed_pipeline",
            caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
        )
        branch_approval_id = branch_approval.id

    other_project = Project(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        name="Other",
        owner_id=admin_user.id,
    )
    db_session.add(other_project)
    db_session.commit()
    other_entity = _seed_entity(db_session, other_project, name="Other Church")
    other_type = create_operation_type(
        db_session,
        project=other_project,
        name="send_review",
        display_name="Send review",
        target_entity_type="church",
        approval_policy={"requires_approval": True, "required_role": "editor"},
        execution_adapter="noop",
        actor_id=admin_user.id,
    )
    create_operation_run(
        db_session,
        operation_type=other_type,
        target_entity=other_entity,
        actor_id=admin_user.id,
        proposed_by_kind="agent",
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
    )
    db_session.commit()

    main_count = admin_client.get(
        f"/api/ontology/operation-runs/pending-count?project_id={project.id}"
    )
    assert main_count.status_code == 200, main_count.text
    assert main_count.json() == {"count": 2}
    main_listing = admin_client.get(
        f"/api/ontology/operation-runs?project_id={project.id}&status=pending_approval"
    )
    assert main_listing.status_code == 200, main_listing.text
    assert str(branch_approval_id) not in {row["id"] for row in main_listing.json()}

    branch_headers = {"X-Lodge-Branch-Id": str(branch.id)}
    branch_count = admin_client.get(
        f"/api/ontology/operation-runs/pending-count?project_id={project.id}",
        headers=branch_headers,
    )
    assert branch_count.status_code == 200, branch_count.text
    assert branch_count.json() == {"count": 1}
    branch_listing = admin_client.get(
        f"/api/ontology/operation-runs?project_id={project.id}&status=pending_approval",
        headers=branch_headers,
    )
    assert branch_listing.status_code == 200, branch_listing.text
    assert [row["id"] for row in branch_listing.json()] == [str(branch_approval_id)]


def test_branch_recorded_run_is_actionable_by_id_from_main(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user,
) -> None:
    """A run recorded inside a branch can be decided by id from Main.

    The queue listing stays exactly branch-scoped (asserted above), but the
    decision endpoints resolve a run by id across branches on purpose. The
    surfaces that hand an operator a run id -- the SQL tool's view, the agent
    control tool's list action -- enumerate every branch, so an id the
    operator can see has to be actionable. Before this, the by-id lookup was
    branch-scoped while enumeration was not, and cancelling a branch-recorded
    run from Main answered "operation run not found" for a row the query kept
    returning: a phantom that could not be cleared from either side.

    The mutation still lands inside the run's own checkout via
    ``in_recorded_scope``, so branch isolation of the write is preserved.
    """
    entity = _seed_entity(db_session, project)
    operation_type = create_operation_type(
        db_session,
        project=project,
        name="phantom_cleanup",
        display_name="Phantom cleanup",
        target_entity_type="church",
        approval_policy={"requires_approval": True, "required_role": "editor"},
        execution_adapter="noop",
        actor_id=admin_user.id,
    )
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Stale run branch",
        clock_at=datetime.now(timezone.utc),
    )
    db_session.add(branch)
    db_session.flush()
    with branch_scope(branch.id):
        run = create_operation_run(
            db_session,
            operation_type=operation_type,
            target_entity=entity,
            parameters={"subject": "Hello"},
            actor_id=admin_user.id,
            caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
        )
        run_id = run.id
        assert run.project_branch_id == branch.id
    db_session.commit()

    # Main's queue does not list it: content isolation is unchanged.
    main_queue = admin_client.get(
        f"/api/ontology/operation-runs?project_id={project.id}&status=pending_approval"
    )
    assert main_queue.status_code == 200, main_queue.text
    assert str(run_id) not in {row["id"] for row in main_queue.json()}

    # But it is reachable by id, which is what clears a stale run.
    cancelled = admin_client.post(f"/api/ontology/operation-runs/{run_id}/cancel")
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["status"] == "cancelled"

    db_session.expire_all()
    with branch_scope(branch.id):
        reloaded = db_session.get(type(run), run_id)
        assert reloaded is not None
        assert reloaded.status == "cancelled"
        # The write stayed in the branch that owns the run.
        assert reloaded.project_branch_id == branch.id


def test_main_recorded_run_is_actionable_by_id_from_a_branch(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user,
) -> None:
    """The reverse direction: exact scoping excludes Main rows from a branch.

    ``ontology_operation_runs`` is an EXACT scope table, so a branch sees
    only its own rows -- a Main run is as invisible from a branch as a branch
    run is from Main. The by-id path must cross in both directions or an
    agent that checked out a branch mid-conversation could no longer clear
    the Main runs it had just been looking at.
    """
    entity = _seed_entity(db_session, project)
    operation_type = create_operation_type(
        db_session,
        project=project,
        name="main_cleanup",
        display_name="Main cleanup",
        target_entity_type="church",
        approval_policy={"requires_approval": True, "required_role": "editor"},
        execution_adapter="noop",
        actor_id=admin_user.id,
    )
    run = create_operation_run(
        db_session,
        operation_type=operation_type,
        target_entity=entity,
        parameters={"subject": "Hello"},
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    run_id = run.id
    assert run.project_branch_id is None
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Reader branch",
        clock_at=datetime.now(timezone.utc),
    )
    db_session.add(branch)
    db_session.commit()

    cancelled = admin_client.post(
        f"/api/ontology/operation-runs/{run_id}/cancel",
        headers={"X-Lodge-Branch-Id": str(branch.id)},
    )
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["status"] == "cancelled"

    db_session.expire_all()
    reloaded = db_session.get(type(run), run_id)
    assert reloaded is not None
    assert reloaded.status == "cancelled"
    assert reloaded.project_branch_id is None


def test_control_tool_list_enumerates_runs_across_branches(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user,
) -> None:
    """``control_ontology_operation`` list finds runs in every branch.

    Enumeration is what makes a stale run clearable: before this action the
    only way to discover a blocking run id was raw SQL, and the agent was
    told to go write it. The action is deliberately unscoped by branch and
    reports each run's ``project_branch_id``, because a run stranded in a
    branch is the case that needs finding. It classifies as a pure read so
    the loop's provenance gate does not demand lineage for a listing.
    """
    from backend.core.agent import permissions
    from backend.core.agent.ontology_operation_control_tool import (
        ControlOntologyOperationTool,
    )

    entity = _seed_entity(db_session, project)
    operation_type = create_operation_type(
        db_session,
        project=project,
        name="enumerate_me",
        display_name="Enumerate me",
        target_entity_type="church",
        approval_policy={"requires_approval": True, "required_role": "editor"},
        execution_adapter="noop",
        actor_id=admin_user.id,
    )
    main_run = create_operation_run(
        db_session,
        operation_type=operation_type,
        target_entity=entity,
        parameters={"subject": "Main"},
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    main_run_id = main_run.id
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Enumeration branch",
        clock_at=datetime.now(timezone.utc),
    )
    db_session.add(branch)
    db_session.flush()
    peer = _seed_peer_entity(db_session, project, "Second Church")
    with branch_scope(branch.id):
        branch_run = create_operation_run(
            db_session,
            operation_type=operation_type,
            target_entity=peer,
            parameters={"subject": "Branch"},
            actor_id=admin_user.id,
            caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
        )
        branch_run_id = branch_run.id
    db_session.commit()

    tool = ControlOntologyOperationTool(
        session_factory,
        project.id,
        user_id=admin_user.id,
    )
    # A listing is a read: not gated, and owed no provenance marker.
    assert tool.mutation_kind({"action": "list"}) == permissions.READ
    assert tool.mutation_kind({"action": "cancel"}) == "ontology_operation"

    result = tool._list_runs({"action": "list"})
    assert result["ok"] is True, result
    listed = {row["id"] for row in result["operation_runs"]}
    assert {str(main_run_id), str(branch_run_id)} <= listed
    assert result["statuses"] == [
        "draft",
        "pending_approval",
        "approved",
        "executing",
        "pending_output_review",
    ]

    narrowed = tool._list_runs({"action": "list", "target_entity_id": str(entity.id)})
    assert narrowed["ok"] is True, narrowed
    assert {row["id"] for row in narrowed["operation_runs"]} == {str(main_run_id)}

    rejected = tool._list_runs({"action": "list", "status": ["not_a_status"]})
    assert rejected["ok"] is False
    assert "unknown status" in rejected["error"]


def test_cross_branch_load_refuses_a_run_whose_tenant_left_its_project(
    db_session: Session,
    project: Project,
    admin_user,
) -> None:
    """A tenant-inconsistent run is not loadable by id at all.

    The cross-branch loaders skip the branch predicate, so the row arrives
    without the boundary that normally sits between scopes, and the caller
    authorizes on `run.project_id`. But downstream code trusts
    `run.tenant_id` on its own -- the event trail query and the email sender
    identity both take it as a tenant filter -- and it is copied from the
    target entity at creation, not from the project. A project-role check
    says nothing about that second field, so the loader states the invariant
    instead of assuming it.
    """
    from backend.modules.ontology.operations.run_scope import (
        load_operation_run,
        load_operation_runs,
    )

    entity = _seed_entity(db_session, project)
    operation_type = create_operation_type(
        db_session,
        project=project,
        name="tenant_invariant",
        display_name="Tenant invariant",
        target_entity_type="church",
        approval_policy={"requires_approval": True, "required_role": "editor"},
        execution_adapter="noop",
        actor_id=admin_user.id,
    )
    run = create_operation_run(
        db_session,
        operation_type=operation_type,
        target_entity=entity,
        parameters={"subject": "Hello"},
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    run_id = run.id
    db_session.commit()

    assert load_operation_run(db_session, run_id) is not None
    assert set(load_operation_runs(db_session, [run_id])) == {run_id}

    # Simulate the corruption the invariant guards: the run's tenant drifts
    # away from its project's.
    db_session.exec(
        text(
            "UPDATE ontology_operation_runs SET tenant_id = :tenant WHERE id = :run_id"
        ).bindparams(tenant=uuid.uuid4(), run_id=run_id)
    )
    db_session.commit()
    db_session.expire_all()

    assert load_operation_run(db_session, run_id) is None
    assert load_operation_runs(db_session, [run_id]) == {}


def test_email_preview_from_main_resolves_the_branch_copy(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user,
) -> None:
    """Previewing a branch run from Main must read the branch's entity.

    The preview's recipients and body are sourced from the target entity's
    properties. Resolving them in the caller's checkout would show a reviewer
    on Main the draft built from Main's copy, and they would approve a branch
    run on the strength of a message it would never send.
    """
    entity = _seed_entity(db_session, project)
    operation_type = create_operation_type(
        db_session,
        project=project,
        name="send_preview",
        display_name="Send preview",
        target_entity_type="church",
        approval_policy={"requires_approval": True, "required_role": "editor"},
        execution_adapter="email",
        adapter_config={"provider": "resend"},
        actor_id=admin_user.id,
    )
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Preview branch",
        clock_at=datetime.now(timezone.utc),
    )
    db_session.add(branch)
    db_session.flush()
    with branch_scope(branch.id):
        run = create_operation_run(
            db_session,
            operation_type=operation_type,
            target_entity=entity,
            parameters={
                "subject": "Branch subject",
                "body_text": "Branch body",
                "to": ["branch@example.com"],
            },
            actor_id=admin_user.id,
            caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
        )
        run_id = run.id
        assert run.project_branch_id == branch.id
    db_session.commit()

    preview = admin_client.get(f"/api/ontology/operation-runs/{run_id}/email-preview")
    # The operation type is branch-scoped too; resolving it from Main used to
    # find no email operation and return no preview. Reaching a real preview at all proves both
    # the type and the target were resolved in the run's recorded checkout.
    assert preview.status_code == 200, preview.text
    payload = preview.json()
    assert payload["subject"] == "Branch subject"
    assert payload["to"] == ["branch@example.com"]


def test_a_decision_acts_in_the_runs_recorded_scope_not_the_callers(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user,
) -> None:
    """Product semantic, not an implementation detail.

    A decision taken by id acts in the scope the run recorded, including
    Main. A caller standing in a branch therefore executes a Main run for
    real -- external effects included. This is not new authority (the same
    caller reaches the same run by dropping the branch header, and project
    role is the boundary either way), but "work done in a branch stays in the
    branch" does not constrain a decision taken by id, and that has to be
    asserted rather than left to be discovered.
    """
    entity = _seed_entity(db_session, project)
    operation_type = create_operation_type(
        db_session,
        project=project,
        name="acts_in_recorded_scope",
        display_name="Acts in recorded scope",
        target_entity_type="church",
        approval_policy={
            "requires_approval": False,
            "allow_auto_execute": True,
            "required_role": "editor",
        },
        execution_adapter="noop",
        resulting_state="drafted",
        actor_id=admin_user.id,
    )
    run = create_operation_run(
        db_session,
        operation_type=operation_type,
        target_entity=entity,
        parameters={"subject": "Main effect"},
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    run_id = run.id
    assert run.project_branch_id is None
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Bystander branch",
        clock_at=datetime.now(timezone.utc),
    )
    db_session.add(branch)
    db_session.commit()

    executed = admin_client.post(
        f"/api/ontology/operation-runs/{run_id}/execute",
        headers={"X-Lodge-Branch-Id": str(branch.id)},
    )
    assert executed.status_code == 200, executed.text
    assert executed.json()["status"] == "succeeded"

    db_session.expire_all()
    # The effect landed on Main, where the run lives -- not in the branch the
    # caller happened to be standing in.
    state = db_session.exec(
        text(
            "SELECT state, project_branch_id FROM ontology_object_states "
            "WHERE entity_id = :entity_id"
        ).bindparams(entity_id=entity.id)
    ).all()
    assert [(row[0], row[1]) for row in state] == [("drafted", None)]


def test_a_failed_execution_survives_the_request_transaction(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user,
) -> None:
    """A failure has to outlive the request that caused it.

    ``_execute_operation_run_scoped`` records status=failed, the failure
    event, and the state history before re-raising -- but the single REST
    mutation and the agent tool both let the session exit without committing,
    so all of it rolled back. An outcome-driven rule cannot consume an event
    that disappears with the request, and the operator sees an operation stuck
    in `approved` with no trace of why.
    """
    entity = _seed_entity(db_session, project)
    operation_type = create_operation_type(
        db_session,
        project=project,
        name="explodes_on_send",
        display_name="Explodes on send",
        target_entity_type="church",
        approval_policy={
            "requires_approval": False,
            "allow_auto_execute": True,
            "required_role": "editor",
        },
        execution_adapter="noop",
        # Two effects: the first writes, the second names an entity type that
        # does not exist and blows up inside execution. That is the shape that
        # proves both halves -- the first effect must not survive, the failure
        # record must.
        effect_schema={
            "version": 1,
            "effects": [
                {
                    "kind": "create_entity",
                    "entity_type": "church",
                    "canonical_name": {"literal": "Partial Write Sentinel"},
                    "properties": {},
                },
                {
                    # Valid at authoring time, unresolvable at execution: the
                    # parameter is never supplied, so the name renders empty
                    # and create_entity refuses it mid-schema.
                    "kind": "create_entity",
                    "entity_type": "church",
                    "canonical_name": {"parameter": "name_never_supplied"},
                    "properties": {},
                },
            ],
        },
        actor_id=admin_user.id,
    )
    run = create_operation_run(
        db_session,
        operation_type=operation_type,
        target_entity=entity,
        parameters={},
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    run_id = run.id
    db_session.commit()

    response = admin_client.post(f"/api/ontology/operation-runs/{run_id}/execute")
    assert response.status_code in {409, 500}, response.text

    # The first effect wrote before the second failed. The savepoint must have
    # discarded it -- an operation that did half its work and reported none of
    # it is worse than one that did nothing.
    db_session.expire_all()
    sentinel = db_session.exec(
        text("SELECT count(*) FROM entities WHERE canonical_name = 'Partial Write Sentinel'")
    ).one()
    assert sentinel[0] == 0, "a partial effect survived a failed execution"

    # Reopen: the failure must be readable by someone who was not in the
    # transaction that produced it.
    db_session.expire_all()
    reloaded = db_session.exec(
        text("SELECT status, error FROM ontology_operation_runs WHERE id = :i").bindparams(i=run_id)
    ).one()
    assert reloaded[0] == "failed"
    assert reloaded[1]

    events = db_session.exec(
        text(
            "SELECT count(*) FROM domain_events WHERE verb = 'ontology.operation.failed' "
            "AND payload->>'operation_run_id' = :i"
        ).bindparams(i=str(run_id))
    ).one()
    assert events[0] == 1, "exactly one failure event, durably"
