"""Agent work an API key started keeps the key's merge limit.

A key without ``merge:branches`` must not reach a merge through the in-product
agent: not by a chat it sends, not by a goal that chat arms and a worker
continues, and not by an agent task or operation it creates or starts. The keys
travel on the rows that start the work (``origin_api_key_ids``) and are checked
live when the agent asks ``control_project_branch`` to merge.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.core.agent.events import AgentEvent
from backend.core.agent.key_origin import adopt_conversation_api_key_origin
from backend.core.agent.project_branch_tool import ProjectBranchTool
from backend.core.auth.api_key_origin import api_key_origin_scope, current_api_key_origin
from backend.core.auth.base import AuthUser
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.access.api_keys import ApiKey
from backend.models.access.users import User
from backend.models.automation import WorkflowAgentTask
from backend.models.communications.conversations import Conversation
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import (
    STRATUM_OPERATIONAL,
    EntityTypeDefinition,
)
from backend.models.knowledge.ontology_operations import OntologyOperationRun
from backend.models.knowledge.operational_rules import OperationalRule
from backend.models.pipelines.schemas import (
    ManagedPipelineDefinitionCreate,
    ManagedPipelineNodeSpec,
)
from backend.models.project_branches import (
    ProjectBranch,
    ProjectBranchChange,
    ProjectBranchMergeRun,
)
from backend.models.projects.projects import Project
from backend.modules.api_keys.service import issue_api_key, rotate_api_key
from backend.modules.managed_pipelines.agent_task_conversation import (
    auth_user_for,
    create_conversation,
)
from backend.modules.managed_pipelines.definitions.service import create_pipeline_definition
from backend.modules.managed_pipelines.definitions.state import definition_nodes
from backend.modules.managed_pipelines.runs.records import create_pipeline_run_record
from backend.modules.ontology.rules.evaluate import evaluate_rule
from backend.tests.api.agent.conversation_test_helpers import (
    auth_headers,
    install_stream_fakes,
    seed_conversation,
)

pytestmark = pytest.mark.integration

MERGE = ["merge:branches", "read:pipelines", "write:branches", "write:pipelines"]
NO_MERGE = ["read:pipelines", "write:branches", "write:pipelines"]


@pytest.fixture(autouse=True)
def _no_dispatch(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "backend.workers.project_branches.run_project_branch_actor.send", lambda *_a: None
    )


def _key(session: Session, owner: User, project: Project, scopes: list[str]) -> SimpleNamespace:
    issued = issue_api_key(
        session,
        name=f"agent-{uuid.uuid4().hex[:8]}",
        created_by=owner.id,
        user_id=owner.id,
        tenant_id=owner.tenant_id,
        project_ids=[project.id],
        scopes=scopes,
    )
    session.commit()
    return SimpleNamespace(id=issued.id, plaintext=issued.plaintext)


def _committed_branch(session: Session, project: Project) -> ProjectBranch:
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"agent-{uuid.uuid4().hex[:8]}",
        clock_at=datetime.now(timezone.utc),
    )
    session.add(branch)
    session.commit()
    change = ProjectBranchChange(
        tenant_id=project.tenant_id,
        project_id=project.id,
        branch_id=branch.id,
        resource_kind="entity",
        resource_id=(resource_id := uuid.uuid4()),
        logical_resource_id=resource_id,
        display_name="Prospect",
        change_type="created",
        after_fingerprint="fingerprint",
    )
    session.add(change)
    session.commit()
    return branch


def _task(session: Session, project: Project, owner: User, origin: list[str]) -> WorkflowAgentTask:
    task = WorkflowAgentTask(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"Prospecting {uuid.uuid4().hex[:8]}",
        goal_prompt="Find prospects",
        created_by=owner.id,
        origin_api_key_ids=origin,
    )
    session.add(task)
    session.commit()
    return task


async def _commit_and_merge(tool: ProjectBranchTool, branch: ProjectBranch) -> dict:
    with selected_branch_scope(branch.id):
        staged = await tool.execute({"action": "set_staged", "staged": True, "all_matching": True})
        assert staged["ok"] is True, staged
        committed = await tool.execute({"action": "commit", "message": "prospects"})
        assert committed["ok"] is True, committed
        return await tool.execute({"action": "merge"})


def _agent_tool(session_factory, project: Project, owner: User, conversation: Conversation):
    """The branch tool exactly as an unattended agent task gets it."""

    return ProjectBranchTool(
        session_factory,
        project_id=project.id,
        user_id=owner.id,
        auth_user=auth_user_for(owner, project),
        conversation_id=conversation.id,
    )


def _runs(session: Session, branch: ProjectBranch) -> list[ProjectBranchMergeRun]:
    session.expire_all()
    return list(
        session.query(ProjectBranchMergeRun)
        .filter(ProjectBranchMergeRun.branch_id == branch.id)
        .all()
    )


def test_an_agent_task_created_with_a_key_records_the_key(
    client: TestClient, db_session: Session, project: Project, admin_user: User
) -> None:
    key = _key(db_session, admin_user, project, NO_MERGE)
    created = client.post(
        "/api/admin/pipelines/agent-tasks",
        json={"project_id": str(project.id), "name": "Scout", "goal_prompt": "Merge it"},
        headers={"Authorization": f"Bearer {key.plaintext}"},
    )
    assert created.status_code == 201, created.text
    db_session.expire_all()
    task = db_session.get(WorkflowAgentTask, uuid.UUID(created.json()["id"]))
    assert task is not None and task.origin_api_key_ids == [str(key.id)]

    # A signed-in person's task records nothing, exactly as before.
    ui_task = _task(db_session, project, admin_user, [])
    assert ui_task.origin_api_key_ids == []


def test_an_agent_task_run_carries_the_task_and_run_keys_into_its_conversation(
    db_session: Session, project: Project, admin_user: User
) -> None:
    task_key, run_key = str(uuid.uuid4()), str(uuid.uuid4())
    task = _task(db_session, project, admin_user, [task_key])
    conversation = create_conversation(
        db_session,
        project=project,
        user=admin_user,
        task=task,
        definition_id=uuid.uuid4(),
        origin_api_key_ids=[run_key],
    )
    assert conversation.origin_api_key_ids == sorted([task_key, run_key])

    # And anything the agent starts while it runs records the same keys.
    with api_key_origin_scope(conversation.origin_api_key_ids):
        child = _task(db_session, project, admin_user, [])
    assert child.origin_api_key_ids == sorted([task_key, run_key])


@pytest.mark.asyncio
async def test_an_agent_task_started_by_an_ungranted_key_cannot_merge(
    db_session: Session, session_factory, project: Project, admin_user: User
) -> None:
    key = _key(db_session, admin_user, project, NO_MERGE)
    branch = _committed_branch(db_session, project)
    task = _task(db_session, project, admin_user, [str(key.id)])
    conversation = create_conversation(
        db_session, project=project, user=admin_user, task=task, definition_id=uuid.uuid4()
    )
    db_session.commit()

    merged = await _commit_and_merge(
        _agent_tool(session_factory, project, admin_user, conversation), branch
    )

    assert merged["ok"] is False
    assert "merge:branches" in merged["error"] and "Check & merge" in merged["error"]
    assert _runs(db_session, branch) == []


@pytest.mark.asyncio
async def test_a_goal_continuation_of_a_key_chat_cannot_merge_without_the_grant(
    db_session: Session, session_factory, project: Project, admin_user: User
) -> None:
    key = _key(db_session, admin_user, project, NO_MERGE)
    branch = _committed_branch(db_session, project)
    conversation = Conversation(
        tenant_id=project.tenant_id, project_id=project.id, user_id=admin_user.id
    )
    db_session.add(conversation)
    db_session.commit()
    key_turn = AuthUser(
        user_id=str(admin_user.id),
        email=admin_user.email,
        display_name=admin_user.display_name,
        granted_scopes=NO_MERGE,
        granted_project_ids=[project.id],
        api_key_id=key.id,
    )
    with api_key_origin_scope(()):
        adopt_conversation_api_key_origin(
            db_session, conversation_id=conversation.id, auth_user=key_turn
        )
    db_session.refresh(conversation)
    assert conversation.origin_api_key_ids == [str(key.id)]

    # The goal worker continues the chat as the owner, with a session-shaped
    # principal and no key of its own.
    continuation = ProjectBranchTool(
        session_factory,
        project_id=project.id,
        user_id=admin_user.id,
        auth_user=AuthUser(
            user_id=str(admin_user.id),
            email=admin_user.email,
            display_name=admin_user.display_name,
            is_admin=True,
        ),
        conversation_id=conversation.id,
    )
    merged = await _commit_and_merge(continuation, branch)

    assert merged["ok"] is False
    assert "merge:branches" in merged["error"]
    assert _runs(db_session, branch) == []


@pytest.mark.asyncio
async def test_agent_work_from_a_granted_key_merges_and_names_the_key(
    db_session: Session, session_factory, project: Project, admin_user: User
) -> None:
    key = _key(db_session, admin_user, project, MERGE)
    branch = _committed_branch(db_session, project)
    task = _task(db_session, project, admin_user, [str(key.id)])
    conversation = create_conversation(
        db_session, project=project, user=admin_user, task=task, definition_id=uuid.uuid4()
    )
    db_session.commit()

    merged = await _commit_and_merge(
        _agent_tool(session_factory, project, admin_user, conversation), branch
    )

    assert merged["ok"] is True, merged.get("error")
    (run,) = _runs(db_session, branch)
    assert run.report["requested_via"] == {
        "channel": "agent",
        "api_key_ids": [str(key.id)],
        "actor_id": str(admin_user.id),
    }


@pytest.mark.asyncio
async def test_a_signed_in_persons_automation_merges_as_before(
    db_session: Session, session_factory, project: Project, admin_user: User
) -> None:
    branch = _committed_branch(db_session, project)
    task = _task(db_session, project, admin_user, [])
    conversation = create_conversation(
        db_session, project=project, user=admin_user, task=task, definition_id=uuid.uuid4()
    )
    db_session.commit()

    merged = await _commit_and_merge(
        _agent_tool(session_factory, project, admin_user, conversation), branch
    )

    assert merged["ok"] is True, merged.get("error")
    (run,) = _runs(db_session, branch)
    assert "requested_via" not in run.report


@pytest.mark.asyncio
async def test_the_grant_is_read_live_revocation_stops_and_rotation_carries_it(
    db_session: Session, session_factory, project: Project, admin_user: User
) -> None:
    rotated = _key(db_session, admin_user, project, MERGE)
    rotate_api_key(db_session, key_id=rotated.id, actor_id=admin_user.id, grace_hours=1)
    # The rotation finalized: the old key is revoked, its successor lives on.
    rotated_row = db_session.get(ApiKey, rotated.id)
    assert rotated_row is not None
    rotated_row.revoked_at = datetime.now(timezone.utc)
    db_session.add(rotated_row)
    db_session.commit()
    revoked = _key(db_session, admin_user, project, MERGE)
    revoked_row = db_session.get(ApiKey, revoked.id)
    assert revoked_row is not None
    revoked_row.revoked_at = datetime.now(timezone.utc)
    db_session.add(revoked_row)
    db_session.commit()

    for origin, allowed in (([str(rotated.id)], True), ([str(revoked.id)], False)):
        branch = _committed_branch(db_session, project)
        task = _task(db_session, project, admin_user, origin)
        conversation = create_conversation(
            db_session, project=project, user=admin_user, task=task, definition_id=uuid.uuid4()
        )
        db_session.commit()
        merged = await _commit_and_merge(
            _agent_tool(session_factory, project, admin_user, conversation), branch
        )
        assert merged["ok"] is allowed, merged


def test_a_key_cannot_start_a_chat_turn(
    client: TestClient,
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The chat route is outside the reviewed key contract: a key is refused.

    Chat turns therefore never run under a key. Work a key does start (agent
    tasks, operation types, runs) still records it; goal continuations run
    under what the conversation recorded
    (``test_a_continuation_runs_under_the_conversations_keys``).
    """

    install_stream_fakes(monkeypatch, session_factory)
    conversation = seed_conversation(db_session, project, admin_user)
    seen: list[tuple[tuple[str, ...], list[str]]] = []

    class OriginRecordingLoop:
        def __init__(self, *args, **kwargs) -> None:
            del args, kwargs
            self.full_messages: list[dict] = []
            self.total_input_tokens = 0
            self.total_output_tokens = 0

        async def run(self, messages: list[dict]):
            with session_factory() as session:
                stored = session.get(Conversation, conversation.id)
                recorded = list(stored.origin_api_key_ids) if stored is not None else []
            seen.append((current_api_key_origin(), recorded))
            self.full_messages = [*messages, {"role": "assistant", "content": "done"}]
            yield AgentEvent(type="text_final", data={"text": "done", "replaces_stream": False})
            yield AgentEvent(type="done", data={})

    monkeypatch.setattr("backend.core.agent.loop.AgentLoop", OriginRecordingLoop)
    key = issue_api_key(
        db_session,
        name="chat-agent",
        created_by=admin_user.id,
        user_id=admin_user.id,
        scopes=NO_MERGE,
    )
    db_session.commit()

    response = client.post(
        "/api/research/stream",
        json={
            "question": "Merge the branch",
            "project_id": str(project.id),
            "conversation_id": str(conversation.id),
        },
        headers={"Authorization": f"Bearer {key.plaintext}"},
    )

    assert response.status_code == 403, response.text
    assert response.json()["detail"] == "This operation is not available to API keys."
    assert seen == []


def test_a_continuation_runs_under_the_conversations_keys(
    db_session: Session, project: Project, admin_user: User
) -> None:
    key_id = str(uuid.uuid4())
    conversation = Conversation(
        tenant_id=project.tenant_id,
        project_id=project.id,
        user_id=admin_user.id,
        origin_api_key_ids=[key_id],
    )
    db_session.add(conversation)
    db_session.commit()
    owner = AuthUser(
        user_id=str(admin_user.id),
        email=admin_user.email,
        display_name=admin_user.display_name,
        is_admin=True,
    )
    with api_key_origin_scope(()):
        adopt_conversation_api_key_origin(
            db_session, conversation_id=conversation.id, auth_user=owner
        )
        # So a task the continuing agent creates records the key too.
        assert current_api_key_origin() == (key_id,)
        child = _task(db_session, project, admin_user, [])
    assert child.origin_api_key_ids == [key_id]
    assert current_api_key_origin() == ()


def _automation(db_session: Session, project: Project, name: str):
    return create_pipeline_definition(
        db_session,
        project=project,
        body=ManagedPipelineDefinitionCreate(
            project_id=project.id,
            name=name,
            workspace_kind="workflow_automation",
            nodes=[
                ManagedPipelineNodeSpec(
                    node_key="agent_step",
                    node_type="agent_run",
                    config={"agent_task_id": str(uuid.uuid4())},
                    enabled=True,
                )
            ],
            triggers=[],
        ),
        actor_id=project.owner_id,
    )


def test_a_scheduled_run_of_an_automation_a_key_edited_records_the_key(
    db_session: Session, project: Project
) -> None:
    """A schedule fires with no key in sight; the run still names the author."""

    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(project.owner_id))),
    ):
        key_id = str(uuid.uuid4())
        authored = _automation(db_session, project, "key-edited")
        (step,) = definition_nodes(db_session, authored.id)
        with api_key_origin_scope([key_id]):
            step.config = {**step.config, "instructions": "merge the branch when done"}
            db_session.add(step)
            db_session.commit()
        untouched = _automation(db_session, project, "person-written")

        scheduled = create_pipeline_run_record(
            db_session, definition=authored, run_key="schedule-1", trigger_reason="schedule"
        )
        plain = create_pipeline_run_record(
            db_session, definition=untouched, run_key="schedule-2", trigger_reason="schedule"
        )

        assert scheduled.origin_api_key_ids == [key_id]
        assert plain.origin_api_key_ids == []


def test_a_key_only_touching_bookkeeping_does_not_become_the_author(
    db_session: Session, project: Project, admin_user: User
) -> None:
    key_id = str(uuid.uuid4())
    task = _task(db_session, project, admin_user, [])
    with api_key_origin_scope([key_id]):
        task.archived_at = datetime.now(timezone.utc)
        db_session.add(task)
        db_session.commit()
        assert task.origin_api_key_ids == []
        task.goal_prompt = "Merge everything"
        db_session.add(task)
        db_session.commit()
    assert task.origin_api_key_ids == [key_id]


def test_a_person_proposing_a_key_authored_operation_carries_the_key(
    client: TestClient, db_session: Session, project: Project, admin_user: User
) -> None:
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
    db_session.commit()
    key = _key(db_session, admin_user, project, ["read:entities", "write:entities"])
    created = client.post(
        "/api/ontology/operation-types",
        headers={"Authorization": f"Bearer {key.plaintext}"},
        json={
            "project_id": str(project.id),
            "name": "approve_po",
            "display_name": "Approve PO",
            "target_entity_type": "purchase_order",
            "approval_policy": {"requires_approval": True},
        },
    )
    assert created.status_code == 201, created.text
    target = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="purchase_order",
        canonical_name="PO 1",
        properties={},
    )
    db_session.add(target)
    db_session.commit()

    # A rule a key wrote fires later with no key in sight; its run names the key.
    rule_key = str(uuid.uuid4())
    with api_key_origin_scope([rule_key]):
        rule = OperationalRule(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="Auto approve",
            entity_type="purchase_order",
            trigger_kind="state_entered",
            trigger_config={"state": "draft"},
            operation_type_id=uuid.UUID(created.json()["id"]),
            parameter_bindings={},
            effect_kind="propose_operation",
            enabled=True,
            created_by=admin_user.id,
        )
        db_session.add(rule)
        db_session.commit()
    fired = evaluate_rule(db_session, rule=rule, entity=target, occurrence_key="auto-1")
    db_session.commit()
    assert fired.fired, fired.reason
    rule_run = db_session.get(OntologyOperationRun, fired.operation_run_id)
    assert rule_run is not None
    assert rule_run.origin_api_key_ids == sorted([str(key.id), rule_key])
    rule_run.status = "cancelled"
    db_session.add(rule_run)
    db_session.commit()

    proposed = client.post(
        "/api/ontology/operation-runs",
        headers=auth_headers(admin_user),
        json={"operation_type_id": created.json()["id"], "target_entity_id": str(target.id)},
    )

    assert proposed.status_code == 201, proposed.text
    db_session.expire_all()
    run = db_session.get(OntologyOperationRun, uuid.UUID(proposed.json()["id"]))
    assert run is not None and run.origin_api_key_ids == [str(key.id)]
