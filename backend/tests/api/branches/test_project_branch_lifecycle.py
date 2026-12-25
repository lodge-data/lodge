"""Project branch lifecycle integration tests."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.core.ontology.branch_scope import project_branch_scope as branch_scope
from backend.models.access.users import User
from backend.models.communications.agent_goals import ConversationAgentGoal
from backend.models.communications.conversations import Conversation
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.ontology_extraction_batches import (
    BATCH_STATUS_RUNNING,
    SCOPE_KIND_ALL,
    OntologyExtractionBatch,
)
from backend.models.project_branches import (
    ProjectBranch,
)
from backend.models.projects.projects import Project
from backend.models.tables.tabular_ontology import TabularOntologyMaterializationRun
from backend.modules.project_branches.branches import (
    commit_staged_changes,
    enqueue_branch_run,
    record_branch_change,
    set_change_staged,
)
from backend.modules.project_branches.merge import (
    branch_checks,
)
from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import (
    _columns,
    _datatable,
    _mapping,
)

pytestmark = pytest.mark.integration


def test_branch_merge_check_blocks_non_pipeline_background_work(
    db_session: Session,
    project: Project,
) -> None:
    environment = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Active extraction branch",
        clock_at=datetime.now(timezone.utc),
    )
    db_session.add(environment)
    db_session.flush()
    with branch_scope(environment.id):
        batch = OntologyExtractionBatch(
            tenant_id=project.tenant_id,
            project_id=project.id,
            scope_kind=SCOPE_KIND_ALL,
            status=BATCH_STATUS_RUNNING,
        )
        db_session.add(batch)
        db_session.commit()
        batch_id = batch.id

    report = branch_checks(db_session, environment)
    runtime_check = next(check for check in report["checks"] if check["name"] == "runs_settled")
    assert runtime_check["status"] == "failed"
    assert runtime_check["detail"] == "1 branch runtime(s) still active"
    assert runtime_check["examples"] == [f"extraction: {batch_id}"]


def test_branch_merge_check_blocks_a_materialization_that_is_merely_stalled(
    db_session: Session,
    project: Project,
) -> None:
    """``stalled`` is claimed, not finished, so the merge gate must still hold.

    A stalled materialization holds its lease and its worker is still writing
    the graph. Reading the active set as a hand-written ('queued','running')
    lets the merge run concurrently with those writes, which is the exact
    concurrent-writer case this gate exists to stop.
    """

    environment = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Stalled materialization branch",
        clock_at=datetime.now(timezone.utc),
    )
    db_session.add(environment)
    db_session.flush()
    with branch_scope(environment.id):
        table = _datatable(db_session, project, name="Roster", columns=_columns("id", "name"))
        mapping = _mapping(
            db_session,
            table,
            entity_type="person",
            identity_columns=["id"],
            name_column="name",
        )
        run = TabularOntologyMaterializationRun(
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=environment.id,
            datatable_id=table.id,
            mapping_id=mapping.id,
            schema_fingerprint="fingerprint",
            status="stalled",
            lease_expires_at=datetime.now(timezone.utc) + timedelta(minutes=5),
        )
        db_session.add(run)
        db_session.commit()
        run_id = run.id

    report = branch_checks(db_session, environment)
    runtime_check = next(check for check in report["checks"] if check["name"] == "runs_settled")

    assert runtime_check["status"] == "failed"
    assert runtime_check["examples"] == [f"materialization: {run_id}"]


def test_stop_pauses_goal_on_conversation_branch_after_ui_switch(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Stop must follow the run, not the branch currently selected in the UI."""

    class _RunManager:
        def __init__(self) -> None:
            self.cancelled: list[uuid.UUID] = []

        async def cancel(self, conversation_id: uuid.UUID) -> bool:
            self.cancelled.append(conversation_id)
            return True

    run_manager = _RunManager()
    monkeypatch.setattr("backend.api.research.stream.run_manager", run_manager)

    environment = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Run-owned branch",
        clock_at=datetime.now(timezone.utc),
    )
    db_session.add(environment)
    db_session.flush()
    with branch_scope(environment.id):
        conversation = Conversation(
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=environment.id,
            user_id=admin_user.id,
            title="Stop me after switching branches",
        )
        db_session.add(conversation)
        db_session.flush()
        goal = ConversationAgentGoal(
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=environment.id,
            user_id=admin_user.id,
            conversation_id=conversation.id,
            objective="Keep working until stopped",
        )
        db_session.add(goal)
        conversation_id = conversation.id
        goal_id = goal.id
        db_session.commit()

    # No branch header: this reproduces the UI having switched away from the
    # branch that owns the still-running conversation.
    response = admin_client.post(f"/api/research/stream/{conversation_id}/cancel")

    assert response.status_code == 202, response.text
    assert response.json() == {"cancelled": True}
    assert run_manager.cancelled == [conversation_id]
    with branch_scope(environment.id):
        db_session.expire_all()
        paused_goal = db_session.get(ConversationAgentGoal, goal_id)
        assert paused_goal is not None
        assert paused_goal.status == "paused"
        assert paused_goal.terminal_reason == "operator pressed Stop"


def test_branch_switch_lock_tracks_durable_agent_scope(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def no_live_stream(_conversation_id: uuid.UUID) -> bool:
        return False

    monkeypatch.setattr(
        "backend.api.research.stream.run_manager.is_active",
        no_live_stream,
    )
    environment = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Agent-owned branch",
        clock_at=datetime.now(timezone.utc),
    )
    db_session.add(environment)
    db_session.flush()
    with branch_scope(environment.id):
        conversation = Conversation(
            tenant_id=project.tenant_id,
            project_id=project.id,
            user_id=project.owner_id,
            title="Branch build",
        )
        db_session.add(conversation)
        db_session.flush()
        goal = ConversationAgentGoal(
            tenant_id=project.tenant_id,
            project_id=project.id,
            user_id=project.owner_id,
            conversation_id=conversation.id,
            objective="Finish the branch build",
        )
        db_session.add(goal)
        db_session.commit()

    response = admin_client.get(
        "/api/admin/pipelines/branches/switch-lock",
        params={
            "project_id": str(project.id),
            "branch_id": str(environment.id),
        },
    )
    assert response.status_code == 200, response.text
    assert response.json() == {
        "blocked": True,
        "active_run_count": 0,
        "active_goal_count": 1,
        "message": (
            "The agent is still stopping. Wait for it to finish before switching branches."
        ),
    }

    with branch_scope(environment.id):
        stored_goal = db_session.get(ConversationAgentGoal, goal.id)
        assert stored_goal is not None
        stored_goal.status = "complete"
        db_session.add(stored_goal)
        db_session.commit()

    response = admin_client.get(
        "/api/admin/pipelines/branches/switch-lock",
        params={
            "project_id": str(project.id),
            "branch_id": str(environment.id),
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["blocked"] is False


def test_branch_switch_stops_hidden_server_run_and_goal(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Checkout remains recoverable after a React remount loses its run handle."""

    class _RunManager:
        def __init__(self) -> None:
            self.active: set[uuid.UUID] = set()
            self.cancelled: list[uuid.UUID] = []

        async def is_active(self, conversation_id: uuid.UUID) -> bool:
            return conversation_id in self.active

        async def cancel(self, conversation_id: uuid.UUID) -> bool:
            self.cancelled.append(conversation_id)
            was_active = conversation_id in self.active
            self.active.discard(conversation_id)
            return was_active

    run_manager = _RunManager()
    monkeypatch.setattr("backend.api.research.stream.run_manager", run_manager)

    environment = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Hidden run branch",
        clock_at=datetime.now(timezone.utc),
    )
    db_session.add(environment)
    db_session.flush()
    with branch_scope(environment.id):
        conversation = Conversation(
            tenant_id=project.tenant_id,
            project_id=project.id,
            user_id=admin_user.id,
            title="Still running after remount",
        )
        db_session.add(conversation)
        db_session.flush()
        goal = ConversationAgentGoal(
            tenant_id=project.tenant_id,
            project_id=project.id,
            user_id=admin_user.id,
            conversation_id=conversation.id,
            objective="Keep going",
        )
        db_session.add(goal)
        db_session.commit()
        conversation_id = conversation.id
        goal_id = goal.id
    run_manager.active.add(conversation_id)

    response = admin_client.post(
        "/api/admin/pipelines/branches/stop-agents",
        params={"project_id": str(project.id), "branch_id": str(environment.id)},
    )

    assert response.status_code == 200, response.text
    assert response.json() == {
        "blocked": False,
        "active_run_count": 0,
        "active_goal_count": 0,
        "message": None,
    }
    assert run_manager.cancelled == [conversation_id]
    with branch_scope(environment.id):
        db_session.expire_all()
        stopped_goal = db_session.get(ConversationAgentGoal, goal_id)
        assert stopped_goal is not None
        assert stopped_goal.status == "stopped"
        assert stopped_goal.terminal_reason == "operator switched project branches"


def test_invalid_branch_header_never_falls_back_to_live(
    admin_client: TestClient,
    project: Project,
) -> None:
    response = admin_client.post(
        "/api/admin/pipelines/definitions",
        headers={"X-Lodge-Branch-Id": "not-a-uuid"},
        json={
            "project_id": str(project.id),
            "name": "Must not reach Live",
            "status": "draft",
            "workspace_kind": "workflow_automation",
            "nodes": [],
            "triggers": [],
        },
    )

    assert response.status_code == 400
    assert "must be a UUID" in response.text


def test_asking_to_merge_again_never_resets_a_claimed_run(
    db_session: Session,
    project: Project,
) -> None:
    """Clicking merge a second time used to requeue a run under its worker.

    A merge commits promotion partway through, so re-executing it can promote
    the same resources into Main twice. Recovery owns the decision now: a run
    whose worker died is failed with a reason and the branch is handed back,
    rather than silently restarted by an impatient second click.
    """
    environment = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Recoverable merge",
        clock_at=datetime.now(timezone.utc),
    )
    db_session.add(environment)
    db_session.flush()
    with branch_scope(environment.id):
        change = record_branch_change(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            resource_kind="datatable",
            resource_id=uuid.uuid4(),
            display_name="Committed output",
        )
        assert change is not None
        set_change_staged(
            db_session,
            branch=environment,
            change_id=change.id,
            staged=True,
            actor_id=None,
        )
        commit_staged_changes(
            db_session,
            branch=environment,
            actor_id=None,
            message="Commit output",
        )
    run = enqueue_branch_run(
        db_session,
        branch=environment,
        action="merge",
        actor_id=None,
    )
    run.status = "running"
    run.stage = "promoting_datatable"
    run.lease_token = uuid.uuid4()
    run.lease_expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
    db_session.add(run)
    db_session.commit()

    resumed = enqueue_branch_run(
        db_session,
        branch=environment,
        action="merge",
        actor_id=None,
    )

    assert resumed.id == run.id
    assert resumed.status == "running"
    assert resumed.stage == "promoting_datatable"
    assert resumed.lease_token == run.lease_token


def test_project_branch_rejects_committed_relationship_to_uncommitted_entity(
    db_session: Session,
    project: Project,
) -> None:
    environment = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Relationship review",
        clock_at=datetime.now(timezone.utc),
    )
    db_session.add(environment)
    db_session.flush()
    with branch_scope(environment.id):
        committed_entity = Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="person",
            canonical_name="Committed athlete",
            source_locator={"url": "https://example.test/committed"},
        )
        uncommitted_entity = Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="team",
            canonical_name="Uncommitted team",
            source_locator={"url": "https://example.test/working"},
        )
        db_session.add(committed_entity)
        db_session.add(uncommitted_entity)
        db_session.flush()
        relationship = EntityRelationship(
            tenant_id=project.tenant_id,
            project_id=project.id,
            from_entity_id=committed_entity.id,
            to_entity_id=uncommitted_entity.id,
            relationship_type="member_of",
            source_locator={"url": "https://example.test/roster"},
        )
        db_session.add(relationship)
        db_session.flush()
        committed_change = record_branch_change(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            resource_kind="entity",
            resource_id=committed_entity.id,
            display_name=committed_entity.canonical_name,
        )
        record_branch_change(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            resource_kind="entity",
            resource_id=uncommitted_entity.id,
            display_name=uncommitted_entity.canonical_name,
        )
        relationship_change = record_branch_change(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            resource_kind="relationship",
            resource_id=relationship.id,
            display_name="Committed athlete member of Uncommitted team",
        )
        assert committed_change is not None and relationship_change is not None
        set_change_staged(
            db_session,
            branch=environment,
            change_id=committed_change.id,
            staged=True,
            actor_id=None,
        )
        set_change_staged(
            db_session,
            branch=environment,
            change_id=relationship_change.id,
            staged=True,
            actor_id=None,
        )
        commit_staged_changes(
            db_session,
            branch=environment,
            actor_id=None,
            message="Commit reviewed relationship",
        )
    db_session.flush()

    report = branch_checks(db_session, environment)

    endpoint_check = next(
        check for check in report["checks"] if check["name"] == "relationship_endpoints"
    )
    assert report["ready"] is False
    assert endpoint_check["status"] == "failed"
    assert endpoint_check["examples"] == [str(relationship.id)]
