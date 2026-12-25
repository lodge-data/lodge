from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session, select

from backend.core.middleware.tenant_context import tenant_scope
from backend.models.pipelines.definitions import ManagedPipelineDefinition
from backend.models.pipelines.enums import ManagedPipelineRunStatus
from backend.models.pipelines.runs import ManagedPipelineRun, ManagedPipelineRunNode
from backend.models.projects.projects import Project
from backend.workers.managed_pipelines import _mark_run_failed_after_worker_exception


@pytest.fixture(autouse=True)
def pipeline_tenant(project: Project):
    with tenant_scope(project.tenant_id):
        yield


def test_worker_exception_marks_open_run_failed(
    db_session: Session,
    project: Project,
) -> None:
    definition = ManagedPipelineDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"Worker failed closed {uuid.uuid4().hex}",
        status="active",
    )
    run = ManagedPipelineRun(
        tenant_id=project.tenant_id,
        definition_id=definition.id,
        project_id=project.id,
        run_key=f"manual:{uuid.uuid4()}",
        definition_version=1,
        trigger_reason="manual",
        status=ManagedPipelineRunStatus.RUNNING.value,
    )
    running_node = ManagedPipelineRunNode(
        tenant_id=project.tenant_id,
        run_id=run.id,
        definition_id=definition.id,
        project_id=project.id,
        node_key="generate_report",
        node_type="function_run",
        status=ManagedPipelineRunStatus.RUNNING.value,
    )
    pending_node = ManagedPipelineRunNode(
        tenant_id=project.tenant_id,
        run_id=run.id,
        definition_id=definition.id,
        project_id=project.id,
        node_key="email_report",
        node_type="notification",
        status=ManagedPipelineRunStatus.PENDING.value,
    )
    db_session.add_all([definition, run, running_node, pending_node])
    db_session.commit()

    _mark_run_failed_after_worker_exception(
        db_session,
        run_id=run.id,
        exc=RuntimeError("ontology dispatch exploded"),
    )
    db_session.commit()

    db_session.refresh(run)
    assert run.status == ManagedPipelineRunStatus.FAILED.value
    assert run.completed_at is not None
    assert run.terminal_error_summary == "The pipeline stopped: ontology dispatch exploded"
    nodes = {
        node.node_key: node
        for node in db_session.exec(
            select(ManagedPipelineRunNode).where(ManagedPipelineRunNode.run_id == run.id)
        )
    }
    assert nodes["generate_report"].status == ManagedPipelineRunStatus.FAILED.value
    assert nodes["email_report"].status == ManagedPipelineRunStatus.FAILED.value
    assert nodes["generate_report"].error_samples[0]["kind"] == "RuntimeError"


def test_worker_failure_text_names_no_exception_class() -> None:
    from dramatiq.middleware.time_limit import TimeLimitExceeded

    from backend.core.public_errors import INTERNAL, TOO_SLOW
    from backend.modules.ontology.projection.materialization_run_cancellation import (
        CANCELLATION_HOLD_MESSAGE,
        MaterializationRefreshPaused,
    )
    from backend.workers.managed_pipelines import _worker_failure_message

    paused = _worker_failure_message(MaterializationRefreshPaused(CANCELLATION_HOLD_MESSAGE))
    assert paused == f"The pipeline stopped: {CANCELLATION_HOLD_MESSAGE}"
    assert "MaterializationRefreshPaused" not in paused
    assert _worker_failure_message(TimeLimitExceeded()) == TOO_SLOW
    assert _worker_failure_message(RuntimeError()) == INTERNAL
    raw = _worker_failure_message(
        RuntimeError("(psycopg2.errors.QueryCanceled) canceling statement due to statement timeout")
    )
    assert "psycopg2" not in raw
