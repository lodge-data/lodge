"""Branch connector runs must not mutate Main connections or webhook claims."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlmodel import Session

from backend.core.connectors.security.requirements import (
    ConnectionRequired,
    ConnectionRequirement,
    require_step_connection,
)
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.connectors.configs import ConnectorConfig
from backend.models.connectors.ingestion_jobs import IngestionJob
from backend.models.connectors.webhook_events import ConnectorWebhookEvent
from backend.models.pipelines import ManagedPipelineDefinition
from backend.models.pipelines.runs import ManagedPipelineRun, ManagedPipelineRunNode
from backend.models.project_branches import ProjectBranch
from backend.modules.managed_pipelines.connections import check_node_connection
from backend.modules.managed_pipelines.dispatch.connector_events import (
    release_job_events,
    run_event_ids,
)
from backend.modules.managed_pipelines.graph.execution import ExecutionNode
from backend.modules.managed_pipelines.runs.webhook_claims import release_run_events
from backend.modules.managed_pipelines.runtime import connector as runtime
from backend.tests.support.branch_worker import branch_worker_scope
from backend.workers.connectors.branch_state import writable_connector

pytestmark = pytest.mark.integration


def _branch(session, project, user):
    branch = ProjectBranch(
        project_id=project.id, tenant_id=project.tenant_id,
        name=f"Connector test {uuid.uuid4().hex}", created_by=user.id,
    )
    session.add(branch)
    session.commit()
    return branch.id


def test_branch_dispatch_passes_overrides_without_mutating_main_connection(
    db_session: Session, project, connector, admin_user, monkeypatch: pytest.MonkeyPatch
) -> None:
    connector.connector_type = "espn"
    connector.config_json = {"seed_mode": "list", "seed_items": ["401638610"]}
    db_session.add(connector)
    db_session.commit()
    branch_id = _branch(db_session, project, admin_user)
    captured = {}
    monkeypatch.setattr(runtime, "recover_stale_dispatch_lock", lambda *_a: None)
    monkeypatch.setattr(runtime, "acquire_dispatch_lock", lambda *_a: True)
    monkeypatch.setattr(runtime, "run_event_ids", lambda *_a: [])

    def dispatch(_session, _connector, **kwargs):
        captured.update(kwargs)
        return uuid.uuid4()

    monkeypatch.setattr(runtime, "dispatch_connector_sync", dispatch)
    with selected_branch_scope(branch_id), branch_worker_scope(db_session):
        definition = ManagedPipelineDefinition(
            project_id=project.id, tenant_id=project.tenant_id, name="Branch connector",
            owner_id=admin_user.id,
        )
        db_session.add(definition)
        db_session.flush()
        run = ManagedPipelineRun(
            project_id=project.id, tenant_id=project.tenant_id, definition_id=definition.id,
            definition_version=1, run_key=str(uuid.uuid4()), trigger_reason="manual",
            actor_id=admin_user.id,
        )
        db_session.add(run)
        db_session.flush()
        node = ManagedPipelineRunNode(
            project_id=project.id, tenant_id=project.tenant_id, definition_id=definition.id,
            run_id=run.id, node_key="plays", node_type="connector_sync",
        )
        db_session.add(node)
        db_session.flush()
        step = ExecutionNode(
            node_key="plays", node_type="connector_sync", enabled=True, dependencies=[],
            config={"connector_id": str(connector.id), "dispatch_mode": "pipeline",
                    "connector_config": {"teams_table_name": "branch_teams"}},
        )
        runtime.dispatch_connector_node(
            db_session, project=project, definition_node=step, run_node=node,
            run_nodes={}, actor_id=admin_user.id, now=datetime.now(timezone.utc),
        )
        assert captured["config_overrides"] == {"teams_table_name": "branch_teams"}
        assert node.status == "running"
    db_session.refresh(connector)
    assert connector.config_json == {"seed_mode": "list", "seed_items": ["401638610"]}


def test_branch_owned_connection_can_save_its_own_settings(
    db_session: Session, project, connector, admin_user
) -> None:
    connector.connector_type = "espn"
    connector.config_json = {"seed_mode": "list", "seed_items": ["401638610"]}
    db_session.add(connector)
    db_session.commit()
    branch_id = _branch(db_session, project, admin_user)
    with selected_branch_scope(branch_id), branch_worker_scope(db_session):
        branch_connector = writable_connector(db_session, connector.id)
        assert branch_connector is not None and branch_connector.project_branch_id == branch_id
        runtime._persist_connector_node_config(
            db_session, connector=branch_connector,
            config_overrides={"teams_table_name": "branch_teams"},
        )
        assert branch_connector.config_json["teams_table_name"] == "branch_teams"
    db_session.refresh(connector)
    assert "teams_table_name" not in connector.config_json


def test_branch_pipeline_checks_working_connection_without_bypassing_access(
    db_session: Session, project, connector, admin_user
) -> None:
    connector.connector_type = "espn"
    db_session.add(connector)
    db_session.commit()
    logical_id, project_id, tenant_id, actor_id = (
        connector.id, project.id, project.tenant_id, admin_user.id
    )
    branch_id = _branch(db_session, project, admin_user)
    sibling_id = _branch(db_session, project, admin_user)
    project = SimpleNamespace(id=project_id, tenant_id=tenant_id)
    with selected_branch_scope(branch_id), branch_worker_scope(db_session):
        working = writable_connector(db_session, logical_id)
        working_id = working.id
        db_session.commit()
        db_session.expunge_all()
        step = ExecutionNode(
            node_key="source", node_type="connector_sync", enabled=True, dependencies=[],
            config={"connector_id": str(logical_id), "dispatch_mode": "pipeline"},
        )
        check_node_connection(
            db_session, project=project, node=step, actor_id=actor_id,
            run=SimpleNamespace(trigger_reason="manual"), run_node=None,
        )
        requirement = ConnectionRequirement(connector_type="espn")
        assert require_step_connection(
            db_session, requirement=requirement, project_id=project_id, tenant_id=tenant_id,
            actor_id=actor_id, connector_id=logical_id,
        ).id == working_id
        with pytest.raises(HTTPException) as wrong_project:
            require_step_connection(
                db_session, requirement=requirement, project_id=uuid.uuid4(), tenant_id=tenant_id,
                actor_id=actor_id, connector_id=logical_id,
            )
        assert wrong_project.value.status_code == 404
        with pytest.raises(HTTPException) as wrong_tenant:
            require_step_connection(
                db_session, requirement=requirement, project_id=project_id, tenant_id=uuid.uuid4(),
                actor_id=actor_id, connector_id=logical_id,
            )
        assert wrong_tenant.value.status_code == 403
        working = db_session.get(ConnectorConfig, working_id)
        working.status = "disconnected"
        db_session.add(working)
        db_session.flush()
        with pytest.raises(ConnectionRequired):
            check_node_connection(
                db_session, project=project, node=step, actor_id=actor_id,
                run=SimpleNamespace(trigger_reason="manual"), run_node=None,
            )
    with selected_branch_scope(sibling_id), branch_worker_scope(db_session):
        with pytest.raises(ConnectionRequired):
            require_step_connection(
                db_session, requirement=requirement, project_id=project_id, tenant_id=tenant_id,
                actor_id=actor_id, connector_id=working_id,
            )
    with selected_branch_scope(None):
        db_session.expunge_all()
        assert db_session.get(ConnectorConfig, logical_id).status == "active"


@pytest.mark.parametrize("release", ["run", "job"])
def test_branch_finalization_leaves_main_webhook_claims_untouched(
    db_session: Session, project, connector, admin_user, release: str
) -> None:
    run_id = uuid.uuid4()
    job = IngestionJob(
        project_id=project.id, tenant_id=project.tenant_id, started_by=admin_user.id,
        connector_id=connector.id, pipeline_run_id=run_id, job_type="connector_sync",
    )
    db_session.add(job)
    db_session.flush()
    event = ConnectorWebhookEvent(
        project_id=project.id, tenant_id=project.tenant_id, connector_id=connector.id,
        event_id=str(uuid.uuid4()), raw_body="{}", pipeline_run_id=run_id,
        job_id=job.id if release == "job" else None,
    )
    db_session.add(event)
    db_session.commit()
    branch_id = _branch(db_session, project, admin_user)
    db_session.refresh(job)
    db_session.refresh(connector)
    with selected_branch_scope(branch_id):
        assert run_event_ids(db_session, connector, run_id) == []
        count = release_run_events(db_session, run_id) if release == "run" else release_job_events(
            db_session, job
        )
        assert count == 0
    db_session.refresh(event)
    assert event.pipeline_run_id == run_id
    assert run_event_ids(db_session, connector, run_id) == [event.event_id]
    count = release_run_events(db_session, run_id) if release == "run" else release_job_events(
        db_session, job
    )
    assert count == 1
    db_session.refresh(event)
    assert event.pipeline_run_id is None and event.job_id is None
