"""A proposer withdraws their own pending run, and an agent files proposals as its user.

A member whose role lets them propose operation runs but not cancel other
people's runs (a custom "Decision analyst": ``operation.run.propose`` without
``operation.run.cancel``) must still be able to withdraw a proposal they filed,
including one their chat agent filed on their behalf. Withdrawing is not a
review decision, so it needs neither ``operation.run.cancel`` nor a listed
approver role. Everyone else still needs ``operation.run.cancel``.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.core.auth.base import AuthUser
from backend.core.auth.tokens import issue_token_pair
from backend.core.authz.capabilities import KNOWN_CAPABILITIES
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.access.users import User
from backend.models.assets.edges import AssetEdge
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import (
    STRATUM_OPERATIONAL,
    EntityTypeDefinition,
)
from backend.models.knowledge.ontology_operations import (
    OntologyOperationEvent,
    OntologyOperationRun,
)
from backend.models.projects.projects import Project
from backend.modules.permissions import role_definitions
from backend.modules.permissions.members import add_member, add_member_with_role_id
from backend.tests.conftest import _create_user

pytestmark = pytest.mark.integration

RUNS = "/api/ontology/operation-runs"

# A custom role that surfaces both bugs: it may use the agent and propose, but
# holds neither operation.run.cancel nor operation.run.approve.
_DECISION_ANALYST_CAPABILITIES = [
    "project.read",
    "agent.use",
    "agent.tool.read",
    "ontology.data.read",
    "operation.type.read",
    "operation.run.read",
    "operation.run.propose",
    "operation.run.execute",
]


@pytest.fixture
def world(db_session: Session, project: Project) -> dict[str, Any]:
    db_session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="assumption",
            display_name="Assumption",
            stratum=STRATUM_OPERATIONAL,
            operational_config={
                "enabled": True,
                "initial_state": "active",
                "states": [{"name": "active", "display_name": "Active"}],
            },
        )
    )
    analyst_role = role_definitions.create_role(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        scope="project",
        key="decision_analyst",
        name="Decision analyst",
        capabilities=_DECISION_ANALYST_CAPABILITIES,
        actor_capabilities=KNOWN_CAPABILITIES,
    )
    analyst = _create_user(db_session, email="analyst@test.local")
    other_analyst = _create_user(db_session, email="analyst2@test.local")
    blind = _create_user(db_session, email="blind@test.local")
    reviewer = _create_user(db_session, email="reviewer@test.local")
    for member in (analyst, other_analyst, blind, reviewer):
        member.tenant_id = project.tenant_id
        db_session.add(member)
    for member in (analyst, other_analyst):
        add_member_with_role_id(
            db_session, project_id=project.id, user_id=member.id, role_id=analyst_role.id
        )
    # Proposes, but cannot read the run queue.
    blind_role = role_definitions.create_role(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        scope="project",
        key="blind_proposer",
        name="Blind proposer",
        capabilities=["project.read", "operation.type.read", "operation.run.propose"],
        actor_capabilities=KNOWN_CAPABILITIES,
    )
    add_member_with_role_id(
        db_session, project_id=project.id, user_id=blind.id, role_id=blind_role.id
    )
    add_member(db_session, project_id=project.id, user_id=reviewer.id, role="editor")
    db_session.commit()
    return {
        "analyst": analyst,
        "other_analyst": other_analyst,
        "blind": blind,
        "reviewer": reviewer,
    }


def _auth(user: User) -> dict[str, str]:
    return {"Authorization": f"Bearer {issue_token_pair(user).access_token}"}


def _operation_type(
    client: TestClient, admin_user: User, project: Project, **policy: Any
) -> dict[str, Any]:
    response = client.post(
        "/api/ontology/operation-types",
        headers=_auth(admin_user),
        json={
            "project_id": str(project.id),
            "name": "propose_assumption",
            "display_name": "Propose assumption",
            "target_entity_type": "assumption",
            "parameter_schema": {
                "type": "object",
                "properties": {"value": {"type": "string"}},
            },
            "approval_policy": {"requires_approval": True, **policy},
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def _target(db_session: Session, project: Project) -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="assumption",
        canonical_name=f"Assumption {uuid.uuid4().hex[:6]}",
        properties={},
    )
    db_session.add(entity)
    db_session.commit()
    db_session.refresh(entity)
    return entity


def _propose(
    client: TestClient,
    db_session: Session,
    project: Project,
    proposer: User,
    operation_type: dict[str, Any],
) -> str:
    target = _target(db_session, project)
    response = client.post(
        RUNS,
        headers=_auth(proposer),
        json={"operation_type_id": operation_type["id"], "target_entity_id": str(target.id)},
    )
    assert response.status_code == 201, response.text
    assert response.json()["status"] == "pending_approval"
    return response.json()["id"]


def _agent_propose(
    db_session: Session,
    project: Project,
    session_factory,
    user: User,
    operation_type: dict[str, Any],
) -> dict[str, Any]:
    """File a proposal through the chat agent's tool, wired as the chat route wires it."""
    from backend.core.agent.ontology_operation_tools import ProposeOntologyOperationTool
    from backend.tests.unit.agent.test_ontology_operation_agent_tools import (
        _context,
        _conversation,
    )

    target = _target(db_session, project)
    auth_user = AuthUser(
        user_id=str(user.id),
        email=user.email,
        display_name=user.display_name or "",
        tenant_id=project.tenant_id,
    )
    tool = ProposeOntologyOperationTool(
        session_factory, project.id, user_id=user.id, auth_user=auth_user
    )
    conversation = _conversation(db_session, project, user)
    tool.set_invocation_context(_context(conversation, tool.name(), user))
    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(user.id))),
    ):
        result = tool._execute_sync(
            {
                "operation_type_id": operation_type["id"],
                "target_entity_id": str(target.id),
                "parameters": {"value": "replacement"},
                "source_refs": [{"kind": "entity", "id": str(target.id)}],
                "rationale": "The fielded figure superseded the planning estimate.",
            }
        )
    assert result["ok"] is True, result
    return {"run_id": result["operation_run"]["id"], "conversation_id": conversation.id}


def _run(db_session: Session, run_id: str) -> OntologyOperationRun:
    db_session.expire_all()
    run = db_session.get(OntologyOperationRun, uuid.UUID(run_id))
    assert run is not None
    return run


def _cancelled_event(db_session: Session, run_id: str) -> OntologyOperationEvent:
    db_session.expire_all()
    [event] = db_session.exec(
        select(OntologyOperationEvent).where(
            OntologyOperationEvent.operation_run_id == uuid.UUID(run_id),
            OntologyOperationEvent.kind == "cancelled",
        )
    ).all()
    return event


def test_proposer_withdraws_own_pending_run_without_cancel_capability(
    client: TestClient, db_session: Session, project: Project, admin_user: User, world
) -> None:
    op = _operation_type(client, admin_user, project, approver_roles=["editor"])
    run_id = _propose(client, db_session, project, world["analyst"], op)

    withdrawn = client.post(f"{RUNS}/{run_id}/cancel", headers=_auth(world["analyst"]))

    assert withdrawn.status_code == 200, withdrawn.text
    assert withdrawn.json()["status"] == "cancelled"
    event = _cancelled_event(db_session, run_id)
    assert event.actor_user_id == world["analyst"].id
    assert event.payload == {"withdrawn_by_proposer": True}


def test_another_proposer_cannot_withdraw_someone_elses_run(
    client: TestClient, db_session: Session, project: Project, admin_user: User, world
) -> None:
    op = _operation_type(client, admin_user, project)
    run_id = _propose(client, db_session, project, world["analyst"], op)

    # Sees the run (operation.run.read), may not cancel it: forbidden, not missing.
    refused = client.post(f"{RUNS}/{run_id}/cancel", headers=_auth(world["other_analyst"]))
    assert refused.status_code == 403, refused.text
    assert "operation.run.cancel" in refused.json()["detail"]

    # Cannot see the run queue at all: the run stays hidden.
    hidden = client.post(f"{RUNS}/{run_id}/cancel", headers=_auth(world["blind"]))
    assert hidden.status_code == 404, hidden.text
    assert _run(db_session, run_id).status == "pending_approval"


def test_proposer_without_cancel_capability_cannot_cancel_an_approved_run(
    client: TestClient, db_session: Session, project: Project, admin_user: User, world
) -> None:
    op = _operation_type(client, admin_user, project)
    run_id = _propose(client, db_session, project, world["analyst"], op)
    approved = client.post(f"{RUNS}/{run_id}/approve", headers=_auth(world["reviewer"]))
    assert approved.status_code == 200, approved.text

    refused = client.post(f"{RUNS}/{run_id}/cancel", headers=_auth(world["analyst"]))

    assert refused.status_code == 403, refused.text
    assert "operation.run.cancel" in refused.json()["detail"]
    assert _run(db_session, run_id).status == "approved"


def test_proposer_without_run_read_still_withdraws_own_run(
    client: TestClient, db_session: Session, project: Project, admin_user: User, world
) -> None:
    op = _operation_type(client, admin_user, project)
    run_id = _propose(client, db_session, project, world["blind"], op)

    withdrawn = client.post(f"{RUNS}/{run_id}/cancel", headers=_auth(world["blind"]))

    assert withdrawn.status_code == 200, withdrawn.text
    # Withdrawing grants no read of the run: id and status only.
    assert withdrawn.json() == {"id": run_id, "status": "cancelled"}
    assert _run(db_session, run_id).status == "cancelled"

    # A proposer who can read runs gets the full run back.
    readable_id = _propose(client, db_session, project, world["analyst"], op)
    full = client.post(f"{RUNS}/{readable_id}/cancel", headers=_auth(world["analyst"]))
    assert full.status_code == 200, full.text
    assert full.json()["operation_type_id"] == op["id"]


def test_agent_filed_proposal_is_attributed_to_its_user_and_withdrawable(
    client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    world,
    session_factory,
) -> None:
    op = _operation_type(
        client, admin_user, project, approver_roles=["editor"], allow_self_approval=False
    )
    analyst = world["analyst"]
    filed = _agent_propose(db_session, project, session_factory, analyst, op)
    run_id = filed["run_id"]

    run = _run(db_session, run_id)
    assert run.proposed_by == analyst.id
    assert run.proposed_by_kind == "agent"
    # The agent and its conversation are recorded as provenance, not as the proposer.
    action_edges = db_session.exec(
        select(AssetEdge).where(
            AssetEdge.downstream_kind == "ontology_operation",
            AssetEdge.downstream_id == run.id,
            AssetEdge.upstream_kind == "conversation",
        )
    ).all()
    assert [edge.upstream_id for edge in action_edges] == [filed["conversation_id"]]
    listed = client.get(RUNS, params={"project_id": str(project.id)}, headers=_auth(analyst)).json()
    [row] = [row for row in listed if row["id"] == run_id]
    assert row["proposed_by"] == str(analyst.id)
    assert row["proposed_by_kind"] == "agent"
    assert row["can_approve"] is False

    withdrawn = client.post(f"{RUNS}/{run_id}/cancel", headers=_auth(analyst))
    assert withdrawn.status_code == 200, withdrawn.text
    assert _run(db_session, run_id).status == "cancelled"


def test_requesting_user_cannot_approve_their_agents_proposal(
    client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    world,
    session_factory,
) -> None:
    op = _operation_type(client, admin_user, project, allow_self_approval=False)
    # The reviewer holds operation.run.approve; their own agent files the run.
    reviewer = world["reviewer"]
    run_id = _agent_propose(db_session, project, session_factory, reviewer, op)["run_id"]

    refused = client.post(f"{RUNS}/{run_id}/approve", headers=_auth(reviewer))

    assert refused.status_code == 403, refused.text
    assert "self-approval" in refused.json()["detail"]
    assert _run(db_session, run_id).status == "pending_approval"


def test_the_agent_control_tool_withdraws_only_its_users_pending_proposal(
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

    op = _operation_type(client, admin_user, project)

    def cancel(user: User, run_id: str) -> dict[str, Any]:
        tool = ControlOntologyOperationTool(session_factory, project.id, user_id=user.id)
        tool.set_invocation_context(
            _context(_conversation(db_session, project, user), tool.name(), user)
        )
        with (
            tenant_scope(project.tenant_id),
            principal_scope(AccessPrincipal("user", str(user.id))),
        ):
            return tool._execute_sync({"operation_run_id": run_id, "action": "cancel"})

    run_id = _agent_propose(db_session, project, session_factory, world["analyst"], op)["run_id"]
    refused = cancel(world["other_analyst"], run_id)
    assert refused["ok"] is False
    assert "operation.run.cancel" in refused["error"]
    assert _run(db_session, run_id).status == "pending_approval"

    withdrawn = cancel(world["analyst"], run_id)
    assert withdrawn["ok"] is True, withdrawn
    assert _run(db_session, run_id).status == "cancelled"
    assert _cancelled_event(db_session, run_id).payload == {"withdrawn_by_proposer": True}


def test_withdrawal_is_rechecked_under_the_row_lock(
    client: TestClient, db_session: Session, project: Project, admin_user: User, world
) -> None:
    """The lifecycle refuses a withdrawal the route's unlocked pre-check let through."""
    from backend.modules.ontology.operations import OperationPolicyError, cancel_operation_run

    op = _operation_type(client, admin_user, project)
    run_id = _propose(client, db_session, project, world["analyst"], op)
    approved = client.post(f"{RUNS}/{run_id}/approve", headers=_auth(world["reviewer"]))
    assert approved.status_code == 200, approved.text
    pending_id = _propose(client, db_session, project, world["analyst"], op)
    capabilities = frozenset(_DECISION_ANALYST_CAPABILITIES)

    for target_id, actor in ((run_id, world["analyst"]), (pending_id, world["other_analyst"])):
        with pytest.raises(
            OperationPolicyError, match="only the user who filed a run can withdraw"
        ):
            cancel_operation_run(
                db_session,
                run=_run(db_session, target_id),
                actor_id=actor.id,
                caller_capabilities=capabilities,
                proposer_withdrawal=True,
            )
        db_session.rollback()
    assert _run(db_session, run_id).status == "approved"
    assert _run(db_session, pending_id).status == "pending_approval"


def test_a_rule_fired_run_is_not_withdrawable_by_the_rule_author(
    client: TestClient, db_session: Session, project: Project, admin_user: User, world
) -> None:
    """A rule proposes under its author's name; the author did not file the run."""
    from backend.models.knowledge.operational_rules import OperationalRule
    from backend.modules.ontology.rules.evaluate import evaluate_rule

    op = _operation_type(client, admin_user, project)
    rule = OperationalRule(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Re-propose",
        entity_type="assumption",
        trigger_kind="state_entered",
        trigger_config={"state": "active"},
        operation_type_id=uuid.UUID(op["id"]),
        parameter_bindings={},
        effect_kind="propose_operation",
        enabled=True,
        created_by=world["analyst"].id,
    )
    db_session.add(rule)
    db_session.flush()
    result = evaluate_rule(
        db_session, rule=rule, entity=_target(db_session, project), occurrence_key="fire-1"
    )
    db_session.commit()
    assert result.fired, result.reason
    run_id = str(result.operation_run_id)
    assert _run(db_session, run_id).proposed_by == world["analyst"].id

    refused = client.post(f"{RUNS}/{run_id}/cancel", headers=_auth(world["analyst"]))

    assert refused.status_code == 403, refused.text
    assert _run(db_session, run_id).status == "pending_approval"


def _held_output_run(
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch,
    *,
    proposer: User,
    launcher: User,
    **policy: Any,
) -> OntologyOperationRun:
    """An agent_task run whose reported output waits in pending_output_review."""
    from backend.tests.api.operations.test_operation_output_review import _launch, _operation

    db_session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="receipt",
            display_name="Receipt",
            stratum=STRATUM_OPERATIONAL,
            operational_config={
                "enabled": True,
                "initial_state": "received",
                "states": [
                    {"name": "received", "display_name": "Received"},
                    {"name": "read", "display_name": "Read"},
                ],
            },
        )
    )
    db_session.commit()
    monkeypatch.setattr(
        "backend.modules.ontology.operations.worker_dispatch.schedule_operation_worker",
        lambda *_args, **_kwargs: None,
    )
    operation = _operation(db_session, project, admin_user, review_agent_output=True, **policy)
    run, _ = _launch(
        db_session,
        project,
        operation,
        proposer=proposer,
        launcher=launcher,
        monkeypatch=monkeypatch,
    )
    assert run.status == "pending_output_review"
    return run


def test_held_agent_output_is_not_withdrawable_with_propose_alone(
    db_session: Session, project: Project, admin_user: User, world, client, monkeypatch
) -> None:
    run = _held_output_run(
        db_session,
        project,
        admin_user,
        monkeypatch,
        proposer=world["analyst"],
        launcher=world["reviewer"],
    )

    refused = client.post(f"{RUNS}/{run.id}/cancel", headers=_auth(world["analyst"]))

    assert refused.status_code == 403, refused.text
    assert "operation.run.cancel" in refused.json()["detail"]
    assert _run(db_session, str(run.id)).status == "pending_output_review"


def test_proposer_cannot_reject_held_output_without_self_approval(
    db_session: Session, project: Project, admin_user: User, world, client, monkeypatch
) -> None:
    editor = _create_user(db_session, email="editor-proposer@test.local")
    editor.tenant_id = project.tenant_id
    db_session.add(editor)
    add_member(db_session, project_id=project.id, user_id=editor.id, role="editor")
    db_session.commit()
    run = _held_output_run(
        db_session,
        project,
        admin_user,
        monkeypatch,
        proposer=editor,
        launcher=world["reviewer"],
        allow_self_approval=False,
    )

    # The proposer holds operation.run.cancel, and is still conflicted.
    refused = client.post(f"{RUNS}/{run.id}/cancel", headers=_auth(editor))
    assert refused.status_code == 403, refused.text
    assert "cannot decide its agent's output" in refused.json()["detail"]
    assert _run(db_session, str(run.id)).status == "pending_output_review"

    rejected = client.post(f"{RUNS}/{run.id}/cancel", headers=_auth(admin_user))
    assert rejected.status_code == 200, rejected.text
    assert _cancelled_event(db_session, str(run.id)).payload == {"allow_self_approval": False}
