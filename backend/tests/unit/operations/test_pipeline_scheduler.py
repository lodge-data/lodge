"""Managed pipeline scheduler recovery checks."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest
from sqlmodel import Session

import backend.workers.managed_pipelines as pipeline_worker
import backend.workers.scheduler as scheduler
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.pipelines.definitions import ManagedPipelineDefinition
from backend.models.pipelines.enums import ManagedPipelineRunStatus
from backend.models.pipelines.runs import ManagedPipelineRun
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("age_seconds", [0, 120])
def test_scheduler_redrives_pending_branch_workflow_in_its_exact_scope(
    monkeypatch: pytest.MonkeyPatch,
    db_session: Session,
    project: Project,
    age_seconds: int,
) -> None:
    environment = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Workflow recovery branch",
        clock_at=datetime.now(timezone.utc),
    )
    db_session.add(environment)
    db_session.flush()
    with selected_branch_scope(environment.id):
        definition = ManagedPipelineDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="Branch workflow",
            status="active",
        )
        db_session.add(definition)
        db_session.flush()
        run = ManagedPipelineRun(
            tenant_id=project.tenant_id,
            definition_id=definition.id,
            project_id=project.id,
            run_key=f"branch-recovery:{uuid.uuid4()}",
            definition_version=1,
            trigger_reason="manual",
            status=ManagedPipelineRunStatus.PENDING.value,
            updated_at=datetime.now(timezone.utc) - timedelta(seconds=age_seconds),
        )
        db_session.add(run)
        db_session.commit()
        run_id = run.id

    dispatched: list[dict[str, Any]] = []
    monkeypatch.setattr(
        pipeline_worker,
        "enqueue_managed_pipeline_advance",
        lambda **kwargs: dispatched.append(kwargs),
    )

    assert scheduler._tick_managed_pipeline_runs(db_session) == 1
    assert dispatched == [
        {
            "run_id": run_id,
            "actor_id": project.owner_id,
            "project_branch_id": environment.id,
            "tenant_id": project.tenant_id,
        }
    ]


def test_scheduler_skips_a_pending_run_whose_offer_is_outstanding(
    monkeypatch: pytest.MonkeyPatch,
    db_session: Session,
    project: Project,
    redis_client: Any,
) -> None:
    from backend.workers.pipeline_offers import offer_key

    definition = ManagedPipelineDefinition(
        tenant_id=project.tenant_id, project_id=project.id, name="Deferred", status="active"
    )
    db_session.add(definition)
    db_session.flush()
    runs = [
        ManagedPipelineRun(
            tenant_id=project.tenant_id,
            definition_id=definition.id,
            project_id=project.id,
            run_key=f"offer:{uuid.uuid4()}",
            definition_version=1,
            trigger_reason="manual",
            status=ManagedPipelineRunStatus.PENDING.value,
        )
        for _ in range(2)
    ]
    db_session.add_all(runs)
    db_session.commit()
    deferred, lost = runs
    redis_client.set(offer_key(deferred.id), "deferred-offer", ex=600)
    dispatched: list[dict[str, Any]] = []
    monkeypatch.setattr(
        pipeline_worker,
        "enqueue_managed_pipeline_advance",
        lambda **kwargs: dispatched.append(kwargs),
    )

    assert scheduler._tick_managed_pipeline_runs(db_session) == 1
    assert [offer["run_id"] for offer in dispatched] == [lost.id]
