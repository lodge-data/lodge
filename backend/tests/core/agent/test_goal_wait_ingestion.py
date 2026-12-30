"""Durable goals resume from real import, pipeline, and mapping state."""

from __future__ import annotations

import asyncio
import uuid
from datetime import timedelta

import pytest
from sqlmodel import Session

from backend.core.agent.goal_snapshot import load_goal
from backend.core.agent.goal_state import create_goal
from backend.core.agent.goal_wait import sweep_goal_waits
from backend.core.agent.goal_wait_kinds import (
    WAIT_KIND_CONNECTOR_IMPORT,
    WAIT_KIND_MANAGED_PIPELINE_RUN,
    WAIT_KIND_TABULAR_MATERIALIZATION,
)
from backend.core.agent.wait_tools import AwaitBackgroundWorkTool
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.base import utcnow
from backend.models.communications.conversations import Conversation
from backend.models.connectors.ingestion_jobs import IngestionJob
from backend.models.pipelines.definitions import ManagedPipelineDefinition
from backend.models.pipelines.runs import ManagedPipelineRun
from backend.models.tables.tabular_ontology import TabularOntologyMaterializationRun
from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import (
    _datatable,
    _mapping,
)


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


def _conversation(session, project, user):
    conversation = Conversation(project_id=project.id, tenant_id=project.tenant_id, user_id=user.id)
    session.add(conversation)
    session.commit()
    create_goal(
        session, conversation_id=conversation.id, objective="Prepare my app", token_budget=None
    )
    return conversation


def _work(session, project, user, kind):
    if kind == WAIT_KIND_CONNECTOR_IMPORT:
        return IngestionJob(
            project_id=project.id,
            tenant_id=project.tenant_id,
            started_by=user.id,
            job_type="connector_sync",
            status="running",
        )
    if kind == WAIT_KIND_MANAGED_PIPELINE_RUN:
        definition = ManagedPipelineDefinition(
            project_id=project.id, tenant_id=project.tenant_id, name="Test pipeline"
        )
        session.add(definition)
        session.flush()
        return ManagedPipelineRun(
            project_id=project.id,
            tenant_id=project.tenant_id,
            definition_id=definition.id,
            definition_version=1,
            run_key=str(uuid.uuid4()),
            trigger_reason="manual",
            status="running",
        )
    table = _datatable(session, project, name="Test source", columns=[], row_count=1)
    mapping = _mapping(
        session, table, entity_type="account", identity_columns=["id"], name_column=None
    )
    return TabularOntologyMaterializationRun(
        project_id=project.id,
        tenant_id=project.tenant_id,
        datatable_id=table.id,
        mapping_id=mapping.id,
        schema_fingerprint=mapping.schema_fingerprint,
        status="running",
    )


@pytest.mark.parametrize(
    ("kind", "finished"),
    [
        (WAIT_KIND_CONNECTOR_IMPORT, "complete"),
        (WAIT_KIND_CONNECTOR_IMPORT, "failed"),
        (WAIT_KIND_MANAGED_PIPELINE_RUN, "succeeded"),
        (WAIT_KIND_MANAGED_PIPELINE_RUN, "awaiting_approval"),
        (WAIT_KIND_TABULAR_MATERIALIZATION, "completed_with_errors"),
        (WAIT_KIND_TABULAR_MATERIALIZATION, "cancelled"),
    ],
)
def test_goal_resumes_when_work_state_changes_without_an_event(
    db_session: Session, session_factory, project, admin_user, kind, finished
):
    conversation = _conversation(db_session, project, admin_user)
    work = _work(db_session, project, admin_user, kind)
    db_session.add(work)
    db_session.commit()
    tool = AwaitBackgroundWorkTool(session_factory, conversation.id)
    result = asyncio.run(tool.execute({"work_ids": [str(work.id)]}))
    assert result["resumes_automatically"] is True, result
    assert sweep_goal_waits(db_session).woken_by_state == 0
    work.status = finished
    db_session.add(work)
    db_session.commit()
    stats = sweep_goal_waits(db_session)
    assert stats.woken_by_state == 1
    goal = load_goal(db_session, conversation.id)
    db_session.refresh(goal)
    assert goal.status == "active" and finished in goal.wake_notice
    assert "Do not assume success" in goal.wake_notice
    assert sweep_goal_waits(db_session).woken_by_state == 0


def test_another_projects_import_cannot_be_awaited(
    db_session: Session, session_factory, project, admin_user
):
    from backend.models.projects.projects import Project

    conversation = _conversation(db_session, project, admin_user)
    other = Project(name="Other", owner_id=admin_user.id, tenant_id=project.tenant_id)
    db_session.add(other)
    db_session.commit()
    work = _work(db_session, other, admin_user, WAIT_KIND_CONNECTOR_IMPORT)
    db_session.add(work)
    db_session.commit()
    tool = AwaitBackgroundWorkTool(session_factory, conversation.id)
    result = asyncio.run(tool.execute({"work_ids": [str(work.id)]}))
    assert (
        "error" in result and "no background work with these ids is visible here" in result["error"]
    )


def test_deleted_import_wakes_goal_with_no_claim_of_success(
    db_session: Session, session_factory, project, admin_user
):
    conversation = _conversation(db_session, project, admin_user)
    work = _work(db_session, project, admin_user, WAIT_KIND_CONNECTOR_IMPORT)
    db_session.add(work)
    db_session.commit()
    tool = AwaitBackgroundWorkTool(session_factory, conversation.id)
    result = asyncio.run(tool.execute({"work_ids": [str(work.id)]}))
    assert result["resumes_automatically"] is True
    db_session.delete(work)
    db_session.commit()
    assert sweep_goal_waits(db_session).woken_by_state == 1
    goal = load_goal(db_session, conversation.id)
    db_session.refresh(goal)
    assert "no longer visible" in goal.wake_notice


def test_a_job_that_times_out_is_not_described_as_waiting_for_a_person(
    db_session: Session, session_factory, project, admin_user
):
    conversation = _conversation(db_session, project, admin_user)
    work = _work(db_session, project, admin_user, WAIT_KIND_CONNECTOR_IMPORT)
    db_session.add(work)
    db_session.commit()
    tool = AwaitBackgroundWorkTool(session_factory, conversation.id)
    asyncio.run(tool.execute({"work_ids": [str(work.id)]}))
    goal = load_goal(db_session, conversation.id)
    db_session.refresh(goal)
    goal.wait_deadline = utcnow() - timedelta(seconds=1)
    db_session.add(goal)
    db_session.commit()

    assert sweep_goal_waits(db_session).woken_by_deadline == 1
    db_session.refresh(goal)
    assert "No completion event arrived" in goal.wake_notice
    assert "person" not in goal.wake_notice
