"""A branch merge keeps the pipeline evidence already recorded on Main."""

from __future__ import annotations

import copy
import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.core.ontology.branch_scope import BranchScopeViolation
from backend.models.pipelines import (
    ManagedPipelineDefinitionVersion,
    ManagedPipelineExternalTriggerDelivery,
    ManagedPipelineTrigger,
)
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines.errors import ManagedPipelineValidationError
from backend.modules.project_branches.merge import (
    claim_branch_run,
    complete_branch_run,
    execute_branch_run,
)
from backend.modules.project_branches.merge_pipeline_graph import merge_pipeline_graph
from backend.tests.support.branch_worker import branch_worker_scope
from backend.tests.support.database_roles import system_scope

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def test_pipeline_graph_merge_requires_governed_promotion(db_session: Session) -> None:
    definition = SimpleNamespace(id=uuid.uuid4())
    with pytest.raises(BranchScopeViolation, match="only the governed branch merge"):
        merge_pipeline_graph(
            db_session, branch_id=uuid.uuid4(), working=definition, main=definition
        )


@pytest.mark.parametrize("remove_trigger", [False, True])
def test_merge_preserves_trigger_delivery_credentials_and_prior_versions(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
    remove_trigger: bool,
) -> None:
    monkeypatch.setattr(
        "backend.api.managed_pipelines.project_branches.run_project_branch_actor.send",
        lambda _run_id: None,
    )
    monkeypatch.setattr(
        "backend.api.managed_pipelines.trigger_runs.enqueue_managed_pipeline_advance",
        lambda **_kwargs: None,
    )
    created = admin_client.post(
        "/api/admin/pipelines/definitions",
        json={
            "project_id": str(project.id),
            "name": "Game intake",
            "nodes": [
                {
                    "node_key": "lookup",
                    "node_type": "ontology_query",
                    "config": {"entity_types": ["game"]},
                }
            ],
            "triggers": [
                {
                    "trigger_key": "upload",
                    "trigger_type": "webhook",
                    "config": {
                        "payload_schema": {"type": "object", "properties": {}},
                        "test_payload": {},
                    },
                },
                {
                    "trigger_key": "schedule",
                    "trigger_type": "interval",
                    "config": {"interval_minutes": 60},
                },
            ],
        },
    )
    assert created.status_code == 201, created.text
    definition = created.json()
    definition_id = uuid.UUID(definition["id"])
    triggers = {trigger["trigger_key"]: trigger for trigger in definition["triggers"]}
    trigger_id = uuid.UUID(triggers["upload"]["id"])
    schedule_id = uuid.UUID(triggers["schedule"]["id"])
    body = {"payload": {}, "event_id": "existing-delivery"}
    url = f"/api/admin/pipelines/definitions/{definition_id}/triggers/upload/runs"
    first = admin_client.post(url, json=body)
    assert first.status_code == 202, first.text
    run_id = uuid.UUID(first.json()["id"])
    credential = admin_client.post(f"/api/admin/pipelines/triggers/{trigger_id}/external-secret")
    assert credential.status_code == 200, credential.text
    secret_hint = credential.json()["secret_hint"]
    prior = db_session.exec(
        select(ManagedPipelineDefinitionVersion).where(
            ManagedPipelineDefinitionVersion.definition_id == definition_id
        )
    ).all()
    before = {row.id: (row.version, copy.deepcopy(row.snapshot)) for row in prior}
    assert before

    made = admin_client.post(
        "/api/admin/pipelines/branches",
        json={"project_id": str(project.id), "name": "Change game intake"},
    )
    assert made.status_code == 201, made.text
    branch_id = made.json()["id"]
    update = {
        "nodes": [
            {
                "node_key": "lookup",
                "node_type": "ontology_query",
                "display_name": "Find game",
                "config": {"entity_types": ["game"]},
            }
        ]
    }
    if remove_trigger:
        update["triggers"] = [
            {
                "trigger_key": "schedule",
                "trigger_type": "interval",
                "config": {"interval_minutes": 60},
            }
        ]
    else:
        update["triggers"] = [
            {
                "trigger_key": "upload",
                "trigger_type": "webhook",
                "display_name": "Reviewed upload",
                "config": {
                    "payload_schema": {"type": "object", "properties": {}},
                    "test_payload": {},
                },
            },
            {
                "trigger_key": "schedule",
                "trigger_type": "interval",
                "config": {"interval_minutes": 60},
            },
        ]
    patched = admin_client.patch(
        f"/api/admin/pipelines/definitions/{definition_id}",
        headers={"X-Lodge-Branch-Id": branch_id},
        json=update,
    )
    assert patched.status_code == 200, patched.text
    next_fire = datetime(2032, 1, 2, tzinfo=timezone.utc)
    last_fire = datetime(2032, 1, 1, tzinfo=timezone.utc)
    with system_scope(db_session):
        schedule = db_session.get(ManagedPipelineTrigger, schedule_id)
        assert schedule is not None
        schedule.next_fire_at = next_fire
        schedule.last_fire_at = last_fire
        db_session.add(schedule)
        db_session.flush()
    changes = admin_client.get(f"/api/admin/pipelines/branches/{branch_id}/changes").json()[
        "changes"
    ]
    change = next(row for row in changes if row["resource_kind"] == "workflow_automation")
    stage = admin_client.post(
        f"/api/admin/pipelines/branches/{branch_id}/changes/stage",
        json={"staged": True, "change_ids": [change["id"]]},
    )
    assert stage.status_code == 200, stage.text
    committed = admin_client.post(
        f"/api/admin/pipelines/branches/{branch_id}/commits",
        json={"message": "Update intake graph"},
    )
    assert committed.status_code == 201, committed.text
    started = admin_client.post(
        f"/api/admin/pipelines/branches/{branch_id}/merge-runs", json={"action": "merge"}
    )
    assert started.status_code == 202, started.text
    merge = claim_branch_run(db_session, run_id=uuid.UUID(started.json()["id"]))
    assert merge is not None
    if remove_trigger:
        with pytest.raises(ManagedPipelineValidationError, match="has received outside calls"):
            with branch_worker_scope(db_session):
                execute_branch_run(db_session, run=merge)
        current = admin_client.get(f"/api/admin/pipelines/definitions/{definition_id}")
        assert current.status_code == 200, current.text
        assert any(trigger["id"] == str(trigger_id) for trigger in current.json()["triggers"])
        assert admin_client.post(url, json=body).json()["id"] == str(run_id)
        return
    with branch_worker_scope(db_session):
        report = execute_branch_run(db_session, run=merge)
        complete_branch_run(db_session, run=merge, lease_token=merge.lease_token, report=report)

    current = admin_client.get(f"/api/admin/pipelines/definitions/{definition_id}")
    assert current.status_code == 200, current.text
    assert current.json()["nodes"][0]["display_name"] == "Find game"
    current_triggers = {trigger["trigger_key"]: trigger for trigger in current.json()["triggers"]}
    assert current_triggers["upload"]["id"] == str(trigger_id)
    assert current_triggers["upload"]["display_name"] == "Reviewed upload"
    assert current_triggers["schedule"]["id"] == str(schedule_id)
    with system_scope(db_session):
        schedule = db_session.get(ManagedPipelineTrigger, schedule_id)
        assert schedule is not None
        db_session.refresh(schedule)
        assert schedule.next_fire_at == next_fire and schedule.last_fire_at == last_fire
    status = admin_client.get(f"/api/admin/pipelines/triggers/{trigger_id}/external-status")
    assert status.status_code == 200, status.text
    assert status.json()["secret_hint"] == secret_hint
    delivery = db_session.exec(
        select(ManagedPipelineExternalTriggerDelivery).where(
            ManagedPipelineExternalTriggerDelivery.trigger_id == trigger_id
        )
    ).one()
    assert delivery.event_id == "existing-delivery" and delivery.run_id == run_id
    after = db_session.exec(
        select(ManagedPipelineDefinitionVersion).where(
            ManagedPipelineDefinitionVersion.definition_id == definition_id
        )
    ).all()
    by_id = {row.id: (row.version, row.snapshot) for row in after}
    assert all(by_id[key] == value for key, value in before.items())
    assert current.json()["active_version"] > max(version for version, _ in before.values())
    assert any(row.version == current.json()["active_version"] for row in after)
    again = admin_client.post(url, json=body)
    assert again.status_code == 202, again.text
    assert again.json()["id"] == str(run_id)
