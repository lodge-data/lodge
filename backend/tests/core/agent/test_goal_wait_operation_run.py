"""A durable goal sleeps while a person decides the action it proposed."""

from __future__ import annotations

import asyncio
import dataclasses
import uuid
from datetime import timedelta

import pytest
from sqlalchemy import text

from backend.core.agent import wait_tools
from backend.core.agent.goal_snapshot import load_goal
from backend.core.agent.goal_state import create_goal
from backend.core.agent.goal_wait import sweep_goal_waits
from backend.core.agent.ontology_operation_tools import ProposeOntologyOperationTool
from backend.core.agent.wait_tools import AwaitBackgroundWorkTool
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.base import utcnow
from backend.models.knowledge.ontology_operations import (
    OPERATION_RUN_STATUSES,
    OntologyOperationRun,
)
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.modules.ontology.operations import create_operation_type
from backend.tests.unit.agent.test_ontology_operation_agent_tools import (
    _context,
    _conversation,
    _entity,
    _entity_type,
)

HELD = {"pending_approval", "executing", "pending_output_review"}


@pytest.fixture(autouse=True)
def no_in_place_wait(monkeypatch):
    """Skip straight to handing the wait over to the host."""
    monkeypatch.setattr("backend.core.agent.wait_tools.IN_PLACE_WAIT_SECONDS", 0)


@pytest.fixture(autouse=True)
def project_principal(project, admin_user):
    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(admin_user.id))),
    ):
        yield


def _propose(session, session_factory, project, user, conversation, *, requires_approval=True):
    _entity_type(session, project)
    entity = _entity(session, project)
    operation_type = create_operation_type(
        session,
        project=project,
        name="send_review",
        display_name="Send review",
        target_entity_type="church",
        parameter_schema={"type": "object", "properties": {}},
        allowed_source_states=["new"],
        resulting_state="review_sent",
        approval_policy={
            "requires_approval": requires_approval,
            "allow_auto_execute": not requires_approval,
            "required_role": "editor",
        },
        execution_adapter="noop",
        actor_id=user.id,
    )
    tool = ProposeOntologyOperationTool(session_factory, project.id, user_id=user.id)
    tool.set_invocation_context(_context(conversation, tool.name(), user))
    result = tool._execute_sync(
        {
            "operation_type_id": str(operation_type.id),
            "target_entity_id": str(entity.id),
            "source_refs": [{"kind": "entity", "id": str(entity.id)}],
        }
    )
    assert result["ok"] is True, result
    return result


def _goal_conversation(session, project, user):
    conversation = _conversation(session, project, user)
    create_goal(
        session, conversation_id=conversation.id, objective="Test the actions", token_budget=None
    )
    return conversation


def _park(session_factory, conversation, run_id, *, user_id=None):
    tool = AwaitBackgroundWorkTool(
        session_factory,
        conversation.id,
        project_id=conversation.project_id,
        user_id=user_id or conversation.user_id,
    )
    return asyncio.run(tool.execute({"work_ids": [str(run_id)]}))


def _set_status(session, run_id, status):
    run = session.get(OntologyOperationRun, uuid.UUID(str(run_id)))
    run.status = status
    session.add(run)
    session.commit()


def test_a_pending_proposal_tells_the_agent_to_wait_for_the_decision(
    db_session, session_factory, project, admin_user
):
    conversation = _goal_conversation(db_session, project, admin_user)
    result = _propose(db_session, session_factory, project, admin_user, conversation)

    run_id = result["operation_run"]["id"]
    assert result["operation_run"]["status"] == "pending_approval"
    assert "await_background_work" in result["next_step"]
    assert run_id in result["next_step"]


def test_a_proposal_nobody_has_to_approve_gives_no_wait_hint(
    db_session, session_factory, project, admin_user
):
    conversation = _goal_conversation(db_session, project, admin_user)
    result = _propose(
        db_session, session_factory, project, admin_user, conversation, requires_approval=False
    )

    assert result["operation_run"]["status"] == "approved"
    assert "next_step" not in result


# "approved" wakes the goal too: a reviewer can approve without running, and
# then the agent is the one who has to run it.
@pytest.mark.parametrize("decided", ["approved", "succeeded", "failed", "cancelled"])
def test_goal_sleeps_until_the_proposal_is_decided(
    db_session, session_factory, project, admin_user, decided
):
    conversation = _goal_conversation(db_session, project, admin_user)
    result = _propose(db_session, session_factory, project, admin_user, conversation)
    run_id = result["operation_run"]["id"]

    parked = _park(session_factory, conversation, run_id)
    assert parked["resumes_automatically"] is True, parked
    for held in ("pending_approval", "executing", "pending_output_review"):
        _set_status(db_session, run_id, held)
        assert sweep_goal_waits(db_session).woken_by_state == 0

    _set_status(db_session, run_id, decided)
    assert sweep_goal_waits(db_session).woken_by_state == 1
    goal = load_goal(db_session, conversation.id)
    db_session.refresh(goal)
    assert goal.status == "active"
    assert f"governed action {run_id} is {decided}" in goal.wake_notice
    assert "Do not assume success" in goal.wake_notice
    # An approved action has not run, so there is no result to send the agent to.
    assert ("read its result" in goal.wake_notice) is (decided != "approved")
    assert ("it has no result yet" in goal.wake_notice) is (decided == "approved")


@pytest.mark.parametrize("status", OPERATION_RUN_STATUSES)
def test_goal_parks_only_while_someone_else_holds_the_action(
    db_session, session_factory, project, admin_user, status
):
    conversation = _goal_conversation(db_session, project, admin_user)
    result = _propose(db_session, session_factory, project, admin_user, conversation)
    run_id = result["operation_run"]["id"]
    _set_status(db_session, run_id, status)

    parked = _park(session_factory, conversation, run_id)

    assert parked["finished"] is (status not in HELD)
    assert parked["work"][0]["status"] == status


def test_another_projects_action_cannot_be_awaited(
    db_session, session_factory, project, admin_user
):
    other = Project(name="Other", owner_id=admin_user.id, tenant_id=project.tenant_id)
    db_session.add(other)
    db_session.commit()
    other_conversation = _goal_conversation(db_session, other, admin_user)
    result = _propose(db_session, session_factory, other, admin_user, other_conversation)

    conversation = _goal_conversation(db_session, project, admin_user)
    refused = _park(session_factory, conversation, result["operation_run"]["id"])

    assert "no background work with these ids is visible here" in refused["error"]


def test_a_goal_on_main_can_wait_for_a_proposal_filed_in_a_branch(
    db_session, session_factory, project, admin_user
):
    conversation = _goal_conversation(db_session, project, admin_user)
    result = _propose(db_session, session_factory, project, admin_user, conversation)
    run_id = result["operation_run"]["id"]
    branch = ProjectBranch(project_id=project.id, tenant_id=project.tenant_id, name="action-test")
    db_session.add(branch)
    db_session.commit()
    # Core UPDATE: the ORM refuses to move a row between branches.
    db_session.execute(
        text("UPDATE ontology_operation_runs SET project_branch_id = :b WHERE id = :r"),
        {"b": branch.id, "r": uuid.UUID(run_id)},
    )
    db_session.commit()
    db_session.expire_all()

    parked = _park(session_factory, conversation, run_id)

    assert parked.get("resumes_automatically") is True, parked
    assert sweep_goal_waits(db_session).woken_by_state == 0


def test_only_a_reader_or_the_proposer_can_wait_on_an_action(
    db_session, session_factory, project, admin_user, monkeypatch
):
    conversation = _goal_conversation(db_session, project, admin_user)
    run_id = _propose(db_session, session_factory, project, admin_user, conversation)[
        "operation_run"
    ]["id"]
    real = wait_tools.resolve_project_authz

    def without_run_read(session, project_id, user):
        authz = real(session, project_id, admin_user.id)
        return dataclasses.replace(authz, capabilities=authz.capabilities - {"operation.run.read"})

    monkeypatch.setattr(wait_tools, "resolve_project_authz", without_run_read)

    refused = _park(session_factory, conversation, run_id, user_id=uuid.uuid4())
    assert "visible here" in refused["error"] and "pending" not in refused["error"]
    assert _park(session_factory, conversation, run_id)["resumes_automatically"] is True


def test_an_unanswered_proposal_wakes_the_goal_saying_it_still_needs_a_person(
    db_session, session_factory, project, admin_user
):
    conversation = _goal_conversation(db_session, project, admin_user)
    result = _propose(db_session, session_factory, project, admin_user, conversation)
    run_id = result["operation_run"]["id"]
    _park(session_factory, conversation, run_id)
    goal = load_goal(db_session, conversation.id)
    db_session.refresh(goal)
    goal.wait_deadline = utcnow() - timedelta(seconds=1)
    db_session.add(goal)
    db_session.commit()

    assert sweep_goal_waits(db_session).woken_by_deadline == 1
    db_session.refresh(goal)
    assert f"governed action {run_id} is pending_approval" in goal.wake_notice
    assert "A person still has to decide it" in goal.wake_notice


def test_a_removed_proposal_wakes_the_goal_without_promising_a_result(
    db_session, session_factory, project, admin_user
):
    conversation = _goal_conversation(db_session, project, admin_user)
    result = _propose(db_session, session_factory, project, admin_user, conversation)
    run_id = result["operation_run"]["id"]
    _park(session_factory, conversation, run_id)
    db_session.delete(db_session.get(OntologyOperationRun, uuid.UUID(run_id)))
    db_session.commit()

    assert sweep_goal_waits(db_session).woken_by_state == 1
    goal = load_goal(db_session, conversation.id)
    db_session.refresh(goal)
    assert "no longer visible" in goal.wake_notice
    assert "no result to read" in goal.wake_notice
