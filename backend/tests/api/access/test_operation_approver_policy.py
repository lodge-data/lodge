"""Per-operation-type approver roles and self-approval.

``operation.run.approve`` lets a principal review runs anywhere in a project.
``approval_policy.approver_roles`` narrows that for one operation type, and
``approval_policy.allow_self_approval: false`` stops a proposer approving their
own run. These tests drive the REST routes the approvals queue, the App
Workspace SDK, and the bulk review all use.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.core.auth.tokens import issue_token_pair
from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.core.authz.capabilities import KNOWN_CAPABILITIES
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import (
    STRATUM_OPERATIONAL,
    EntityTypeDefinition,
)
from backend.models.knowledge.ontology_operations import (
    OntologyOperationEvent,
    OntologyOperationRun,
)
from backend.models.knowledge.operational_rules import OperationalRule
from backend.models.projects.projects import Project
from backend.modules.permissions import role_definitions
from backend.modules.permissions.members import add_member, add_member_with_role_id
from backend.tests.conftest import _create_user
from backend.tests.support.acting_person import acting_as, join_organization

pytestmark = pytest.mark.integration

RUNS = "/api/ontology/operation-runs"


@pytest.fixture
def world(db_session: Session, project: Project) -> dict[str, Any]:
    """A purchase-order type, a sales manager (built-in editor, so holds
    operation.run.approve), a second editor, and an owner holding a custom
    ``po_owner`` role with the editor's capabilities."""
    db_session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="purchase_order",
            display_name="Purchase order",
            stratum=STRATUM_OPERATIONAL,
            operational_config={
                "enabled": True,
                "initial_state": "draft",
                "states": [{"name": "draft", "display_name": "Draft"}],
            },
        )
    )
    manager = _create_user(db_session, email="manager@test.local")
    editor = _create_user(db_session, email="editor@test.local")
    owner = _create_user(db_session, email="owner@test.local")
    for person in (manager, editor, owner):
        join_organization(db_session, person, project.tenant_id)
    add_member(db_session, project_id=project.id, user_id=manager.id, role="editor")
    add_member(db_session, project_id=project.id, user_id=editor.id, role="editor")
    owner_role = role_definitions.create_role(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        scope="project",
        key="po_owner",
        name="Owner",
        capabilities=sorted(BUILTIN_ROLE_CAPABILITIES["editor"]),
        actor_capabilities=KNOWN_CAPABILITIES,
    )
    add_member_with_role_id(
        db_session, project_id=project.id, user_id=owner.id, role_id=owner_role.id
    )
    db_session.commit()
    return {"manager": manager, "editor": editor, "owner": owner, "owner_role": owner_role}


def _auth(user: User) -> dict[str, str]:
    return {"Authorization": f"Bearer {issue_token_pair(user).access_token}"}


def _operation_type(
    client: TestClient, admin_user: User, project: Project, name: str, **policy: Any
) -> dict[str, Any]:
    response = client.post(
        "/api/ontology/operation-types",
        headers=_auth(admin_user),
        json={
            "project_id": str(project.id),
            "name": name,
            "display_name": name.replace("_", " ").title(),
            "target_entity_type": "purchase_order",
            "approval_policy": {"requires_approval": True, **policy},
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def _target(db_session: Session, project: Project, name: str) -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="purchase_order",
        canonical_name=name,
        properties={},
    )
    db_session.add(entity)
    db_session.commit()
    return entity


def _propose(
    client: TestClient,
    db_session: Session,
    project: Project,
    proposer: User,
    operation_type: dict[str, Any],
    **extra: Any,
) -> str:
    target = _target(db_session, project, f"PO {uuid.uuid4().hex[:6]}")
    response = client.post(
        RUNS,
        headers=_auth(proposer),
        json={
            "operation_type_id": operation_type["id"],
            "target_entity_id": str(target.id),
            **extra,
        },
    )
    assert response.status_code == 201, response.text
    assert response.json()["status"] == "pending_approval"
    return response.json()["id"]


def _status(db_session: Session, run_id: str) -> str:
    db_session.expire_all()
    return db_session.get(OntologyOperationRun, uuid.UUID(run_id)).status


def _event(db_session: Session, run_id: str, kind: str) -> OntologyOperationEvent:
    db_session.expire_all()
    [event] = db_session.exec(
        select(OntologyOperationEvent).where(
            OntologyOperationEvent.operation_run_id == uuid.UUID(run_id),
            OntologyOperationEvent.kind == kind,
        )
    ).all()
    return event


def test_only_the_listed_role_approves_or_rejects(
    client: TestClient, db_session: Session, project: Project, admin_user: User, world
) -> None:
    op = _operation_type(client, admin_user, project, "place_order", approver_roles=["po_owner"])
    run_id = _propose(client, db_session, project, world["manager"], op)

    # The editor holds operation.run.approve but not the Owner role.
    for action in ("approve", "cancel"):
        refused = client.post(f"{RUNS}/{run_id}/{action}", headers=_auth(world["editor"]))
        assert refused.status_code == 403, refused.text
        assert "only these roles may" in refused.json()["detail"]
        assert "Owner" in refused.json()["detail"]
    assert _status(db_session, run_id) == "pending_approval"

    # The queue hides the decision from the editor and offers it to the owner.
    listed = client.get(
        RUNS, params={"project_id": str(project.id)}, headers=_auth(world["editor"])
    ).json()
    assert [run["can_approve"] for run in listed if run["id"] == run_id] == [False]
    listed = client.get(
        RUNS, params={"project_id": str(project.id)}, headers=_auth(world["owner"])
    ).json()
    assert [run["can_approve"] for run in listed if run["id"] == run_id] == [True]

    # The App Workspace SDK path: same route, attribution header.
    workspace_id = str(uuid.uuid4())
    approved = client.post(
        f"{RUNS}/{run_id}/approve",
        headers={**_auth(world["owner"]), "X-Lodge-App-Workspace-Id": workspace_id},
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "approved"
    assert _event(db_session, run_id, "approved").payload == {
        "app_workspace_id": workspace_id,
        "approver_roles": ["po_owner"],
        "matched_role": "po_owner",
    }


def test_roles_can_be_named_by_id_and_rejection_is_audited(
    client: TestClient, db_session: Session, project: Project, admin_user: User, world
) -> None:
    role_id = str(world["owner_role"].id)
    op = _operation_type(client, admin_user, project, "place_order", approver_roles=[role_id])
    run_id = _propose(client, db_session, project, world["manager"], op)

    rejected = client.post(f"{RUNS}/{run_id}/cancel", headers=_auth(world["owner"]))

    assert rejected.status_code == 200, rejected.text
    assert _event(db_session, run_id, "cancelled").payload == {
        "approver_roles": [role_id],
        "matched_role": role_id,
    }


def test_bulk_review_enforces_approver_roles(
    client: TestClient, db_session: Session, project: Project, admin_user: User, world
) -> None:
    op = _operation_type(client, admin_user, project, "place_order", approver_roles=["po_owner"])
    run_id = _propose(client, db_session, project, world["manager"], op)

    response = client.post(
        f"{RUNS}/bulk-review",
        headers=_auth(world["editor"]),
        json={"project_id": str(project.id), "run_ids": [run_id], "action": "cancel"},
    )

    assert response.status_code == 200, response.text
    [result] = response.json()["results"]
    assert result["ok"] is False
    assert "only these roles may reject" in result["error"]
    assert _status(db_session, run_id) == "pending_approval"


def test_the_proposer_may_withdraw_but_not_approve_their_own_run(
    client: TestClient, db_session: Session, project: Project, admin_user: User, world
) -> None:
    op = _operation_type(
        client,
        admin_user,
        project,
        "place_order",
        approver_roles=["po_owner"],
        allow_self_approval=False,
    )
    run_id = _propose(client, db_session, project, world["owner"], op)

    refused = client.post(f"{RUNS}/{run_id}/approve", headers=_auth(world["owner"]))
    assert refused.status_code == 403, refused.text
    assert "self-approval" in refused.json()["detail"]
    # Claiming automation in the proposal body does not unlock self-approval.
    spoofed = _propose(
        client,
        db_session,
        project,
        world["owner"],
        op,
        proposed_by_kind="operational_rule",
    )
    assert (
        client.post(f"{RUNS}/{spoofed}/approve", headers=_auth(world["owner"])).status_code == 403
    )

    # Withdrawing one's own proposal is not a review decision: the manager holds
    # no listed role and may still cancel the run they proposed.
    managers_run = _propose(client, db_session, project, world["manager"], op)
    withdrawn = client.post(f"{RUNS}/{managers_run}/cancel", headers=_auth(world["manager"]))
    assert withdrawn.status_code == 200, withdrawn.text
    assert _event(db_session, managers_run, "cancelled").payload == {}


def test_self_approval_off_without_approver_roles(
    client: TestClient, db_session: Session, project: Project, admin_user: User, world
) -> None:
    op = _operation_type(client, admin_user, project, "place_order", allow_self_approval=False)
    run_id = _propose(client, db_session, project, world["manager"], op)

    assert (
        client.post(f"{RUNS}/{run_id}/approve", headers=_auth(world["manager"])).status_code == 403
    )
    approved = client.post(f"{RUNS}/{run_id}/approve", headers=_auth(world["editor"]))
    assert approved.status_code == 200, approved.text
    assert _event(db_session, run_id, "approved").payload == {"allow_self_approval": False}


def test_rule_proposed_runs_are_approvable_by_the_listed_role(
    client: TestClient, db_session: Session, project: Project, admin_user: User, world
) -> None:
    from backend.modules.ontology.rules.evaluate import evaluate_rule

    op = _operation_type(
        client,
        admin_user,
        project,
        "place_order",
        approver_roles=["po_owner"],
        allow_self_approval=False,
    )
    target = _target(db_session, project, "PO rule")
    # The owner authored the rule, so the run is attributed to them; the rule,
    # not the owner, proposed it.
    rule = OperationalRule(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Reorder",
        entity_type="purchase_order",
        trigger_kind="state_entered",
        trigger_config={"state": "draft"},
        operation_type_id=uuid.UUID(op["id"]),
        parameter_bindings={},
        effect_kind="propose_operation",
        enabled=True,
        created_by=world["owner"].id,
    )
    db_session.add(rule)
    db_session.flush()
    result = evaluate_rule(db_session, rule=rule, entity=target, occurrence_key="reorder-1")
    db_session.commit()
    assert result.fired, result.reason
    run_id = str(result.operation_run_id)

    assert (
        client.post(f"{RUNS}/{run_id}/approve", headers=_auth(world["editor"])).status_code == 403
    )
    approved = client.post(f"{RUNS}/{run_id}/approve", headers=_auth(world["owner"]))
    assert approved.status_code == 200, approved.text


def test_admins_decide_only_when_the_policy_lists_admin(
    client: TestClient, db_session: Session, project: Project, admin_user: User, world
) -> None:
    strict = _operation_type(
        client, admin_user, project, "place_order", approver_roles=["po_owner"]
    )
    run_id = _propose(client, db_session, project, world["manager"], strict)
    refused = client.post(f"{RUNS}/{run_id}/approve", headers=_auth(admin_user))
    assert refused.status_code == 403, refused.text

    listed = _operation_type(
        client, admin_user, project, "release_order", approver_roles=["po_owner", "admin"]
    )
    run_id = _propose(client, db_session, project, world["manager"], listed)
    approved = client.post(f"{RUNS}/{run_id}/approve", headers=_auth(admin_user))
    assert approved.status_code == 200, approved.text
    payload = _event(db_session, run_id, "approved").payload
    assert payload["matched_role"] == "admin"
    assert payload["approver_source"] == "system_admin"


def test_policy_validation_rejects_unknown_roles(
    client: TestClient, db_session: Session, project: Project, admin_user: User, world
) -> None:
    def create(policy: dict[str, Any]) -> Any:
        return client.post(
            "/api/ontology/operation-types",
            headers=_auth(admin_user),
            json={
                "project_id": str(project.id),
                "name": "place_order",
                "display_name": "Place order",
                "target_entity_type": "purchase_order",
                "approval_policy": policy,
            },
        )

    unknown = create({"approver_roles": ["no_such_role"]})
    assert unknown.status_code == 422, unknown.text
    assert "no_such_role" in unknown.text
    assert create({"approver_roles": [str(uuid.uuid4())]}).status_code == 422
    assert create({"approver_roles": []}).status_code == 422
    assert create({"allow_self_approval": "maybe"}).status_code == 422
    # A role defined only inside another project is unknown here.
    other = Project(
        id=uuid.uuid4(), tenant_id=project.tenant_id, name="Other", owner_id=admin_user.id
    )
    db_session.add(other)
    db_session.flush()
    foreign = role_definitions.create_role(
        db_session,
        tenant_id=project.tenant_id,
        project_id=other.id,
        scope="project",
        key="other_owner",
        name="Other owner",
        capabilities=["project.read"],
        actor_capabilities=KNOWN_CAPABILITIES,
    )
    db_session.commit()
    assert create({"approver_roles": [str(foreign.id)]}).status_code == 422

    created = create({"approver_roles": ["po_owner", "editor"]})
    assert created.status_code == 201, created.text
    patched = client.patch(
        f"/api/ontology/operation-types/{created.json()['id']}",
        headers=_auth(admin_user),
        json={"approval_policy": {"approver_roles": ["ghost"]}},
    )
    assert patched.status_code == 422, patched.text


def test_absent_keys_leave_approval_unchanged(
    client: TestClient, db_session: Session, project: Project, admin_user: User, world
) -> None:
    op = _operation_type(client, admin_user, project, "place_order")
    run_id = _propose(client, db_session, project, world["manager"], op)

    listed = client.get(
        RUNS, params={"project_id": str(project.id)}, headers=_auth(world["manager"])
    ).json()
    assert [run["can_approve"] for run in listed if run["id"] == run_id] == [True]
    approved = client.post(f"{RUNS}/{run_id}/approve", headers=_auth(world["manager"]))
    assert approved.status_code == 200, approved.text
    assert _event(db_session, run_id, "approved").payload == {}


def test_the_agent_control_tool_decides_under_the_same_policy(
    client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    world,
    session_factory,
) -> None:
    from backend.core.agent.ontology_operation_control_tool import (
        ControlOntologyOperationTool,
    )
    from backend.tests.unit.agent.test_ontology_operation_agent_tools import (
        _context,
        _conversation,
    )

    op = _operation_type(
        client,
        admin_user,
        project,
        "place_order",
        approver_roles=["po_owner"],
        allow_self_approval=False,
    )
    # The owner's own chat agent proposed it: the agent acts as the owner.
    run_id = _propose(client, db_session, project, world["owner"], op, proposed_by_kind="agent")

    def decide(user: User, action: str) -> dict[str, Any]:
        tool = ControlOntologyOperationTool(session_factory, project.id, user_id=user.id)
        conversation = _conversation(db_session, project, user)
        tool.set_invocation_context(_context(conversation, tool.name(), user))
        with acting_as(user, project.tenant_id):
            return tool._execute_sync({"operation_run_id": run_id, "action": action})

    refused = decide(world["editor"], "cancel")
    assert refused["ok"] is False
    assert "only these roles may reject" in refused["error"]
    refused = decide(world["owner"], "approve")
    assert refused["ok"] is False
    assert "self-approval" in refused["error"]
    assert _status(db_session, run_id) == "pending_approval"
