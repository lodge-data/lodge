"""Capacity deferrals must leave a truthful, scoped connector status."""

from __future__ import annotations

import uuid
from contextlib import nullcontext
from datetime import timedelta
from unittest.mock import Mock

import dramatiq
import pytest
from dramatiq.broker import MessageProxy
from dramatiq.middleware import SkipMessage
from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.base import utcnow
from backend.models.connectors.ingestion_jobs import IngestionJob
from backend.models.pipelines.definitions import ManagedPipelineDefinition, ManagedPipelineNode
from backend.models.pipelines.runs import ManagedPipelineRun, ManagedPipelineRunNode
from backend.modules.managed_pipelines.runtime.connector_assets import job_diagnostics
from backend.modules.managed_pipelines.runtime.connector_lifecycle import _connector_job_stale_kind
from backend.modules.metering.admission import AdmissionRefused
from backend.workers import resource_metering
from backend.workers.connector_capacity_progress import (
    WAIT_MESSAGE,
    record_connector_capacity_wait,
)

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def stub_lock_renewal(monkeypatch):
    monkeypatch.setattr(
        "backend.core.connectors.jobs.dispatch.renew_owned_dispatch_lock", lambda *_args: True
    )


@pytest.fixture
def pipeline_principal(project, admin_user):
    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(admin_user.id))),
    ):
        yield


def _message(job: IngestionJob) -> dramatiq.Message:
    return dramatiq.Message(
        queue_name="connectors",
        actor_name="process_connector_sync",
        args=(),
        kwargs={"job_id": str(job.id), "connector_id": str(job.connector_id)},
        options={"tenant_id": str(job.tenant_id) if job.tenant_id else None},
    )


def test_capacity_deferral_persists_visible_wait_without_losing_job_context(
    monkeypatch, db_session: Session, connector, project, admin_user
) -> None:
    job = IngestionJob(
        project_id=project.id,
        tenant_id=project.tenant_id,
        connector_id=connector.id,
        started_by=admin_user.id,
        status="pending",
        job_type="connector_sync",
        result_details={"dispatch_context": {"pipeline_run_id": str(uuid.uuid4())}},
    )
    db_session.add(job)
    db_session.commit()
    original_context = dict(job.result_details["dispatch_context"])
    monkeypatch.setattr(resource_metering, "get_control_session", lambda: nullcontext(db_session))
    message = _message(job)
    broker = Mock()

    with pytest.raises(SkipMessage):
        resource_metering.ResourceMeteringMiddleware._defer(
            broker,
            message,
            message.options,
            AdmissionRefused("compute_ms", "concurrency_exhausted"),
        )

    db_session.refresh(job)
    assert job.status == "pending"
    assert job.result_details["dispatch_context"] == original_context
    assert job_diagnostics(job)["status_message"] == WAIT_MESSAGE
    broker.enqueue.assert_called_once()
    assert record_connector_capacity_wait(db_session, message, job.tenant_id) == (
        job.id,
        connector.id,
        original_context,
    )


@pytest.mark.parametrize(
    ("cause", "expected"),
    [
        (AdmissionRefused("compute_ms"), "An organization administrator can review the limit."),
        (AdmissionRefused("compute_ms", "tenant_unavailable"), "will retry."),
        (RuntimeError("sensitive internal detail"), "will retry."),
    ],
)
def test_deferral_reports_why_work_is_waiting_without_exposing_internal_errors(
    monkeypatch, db_session: Session, connector, project, admin_user, cause, expected
) -> None:
    job = IngestionJob(
        project_id=project.id,
        tenant_id=project.tenant_id,
        connector_id=connector.id,
        started_by=admin_user.id,
        status="pending",
        job_type="connector_sync",
    )
    db_session.add(job)
    db_session.commit()
    monkeypatch.setattr(resource_metering, "get_control_session", lambda: nullcontext(db_session))
    message = _message(job)
    with pytest.raises(SkipMessage):
        resource_metering.ResourceMeteringMiddleware._defer(Mock(), message, message.options, cause)
    db_session.refresh(job)
    assert expected in job_diagnostics(job)["status_message"]
    assert "sensitive internal detail" not in job_diagnostics(job)["status_message"]


def test_capacity_wait_cannot_overwrite_other_scope_or_started_work(
    db_session: Session, connector, project, admin_user
) -> None:
    job = IngestionJob(
        project_id=project.id,
        tenant_id=project.tenant_id,
        connector_id=connector.id,
        started_by=admin_user.id,
        status="pending",
        job_type="connector_sync",
        result_details={"phase": "starting"},
    )
    db_session.add(job)
    db_session.commit()
    message = _message(job)
    assert not record_connector_capacity_wait(db_session, message, uuid.uuid4())
    other_connector = message.copy(kwargs={**message.kwargs, "connector_id": str(uuid.uuid4())})
    assert not record_connector_capacity_wait(db_session, other_connector, job.tenant_id)
    with selected_branch_scope(uuid.uuid4()):
        assert not record_connector_capacity_wait(db_session, message, job.tenant_id)
    job.status = "running"
    db_session.add(job)
    db_session.commit()
    assert not record_connector_capacity_wait(db_session, message, job.tenant_id)
    db_session.refresh(job)
    assert job.result_details == {"phase": "starting"}


def test_recent_capacity_heartbeat_prevents_false_lost_message_recovery(
    db_session: Session, connector, project, admin_user
) -> None:
    now = utcnow()
    job = IngestionJob(
        project_id=project.id,
        tenant_id=project.tenant_id,
        connector_id=connector.id,
        started_by=admin_user.id,
        status="pending",
        job_type="connector_sync",
        created_at=now - timedelta(hours=25),
        updated_at=now - timedelta(hours=25),
    )
    db_session.add(job)
    db_session.commit()
    assert _connector_job_stale_kind(job, now) == "unclaimed"
    message = _message(job)
    record_connector_capacity_wait(db_session, message, job.tenant_id)
    db_session.refresh(job)
    assert _connector_job_stale_kind(job, utcnow()) is None
    first_update = job.updated_at
    record_connector_capacity_wait(db_session, message, job.tenant_id)
    db_session.refresh(job)
    assert job.updated_at == first_update
    job.updated_at = utcnow() - timedelta(minutes=6)
    db_session.add(job)
    db_session.commit()
    record_connector_capacity_wait(db_session, message, job.tenant_id)
    db_session.refresh(job)
    assert job.updated_at > first_update - timedelta(minutes=1)


def test_failed_requeue_does_not_report_a_capacity_wait(
    monkeypatch, db_session: Session, connector, project, admin_user
) -> None:
    job = IngestionJob(
        project_id=project.id,
        tenant_id=project.tenant_id,
        connector_id=connector.id,
        started_by=admin_user.id,
        job_type="connector_sync",
    )
    db_session.add(job)
    db_session.commit()
    monkeypatch.setattr(resource_metering, "get_control_session", lambda: nullcontext(db_session))
    broker = Mock()
    broker.enqueue.side_effect = RuntimeError("broker offline")
    message = MessageProxy(_message(job))
    with pytest.raises(SkipMessage):
        resource_metering.ResourceMeteringMiddleware._defer(
            broker,
            message,
            message.options,
            AdmissionRefused("compute_ms", "concurrency_exhausted"),
        )
    db_session.refresh(job)
    assert not job.result_details
    assert message.failed


def test_capacity_wait_is_mirrored_once_to_its_pipeline_node(
    monkeypatch, db_session: Session, connector, project, admin_user, pipeline_principal
) -> None:
    definition = ManagedPipelineDefinition(
        project_id=project.id, tenant_id=project.tenant_id, name="Import"
    )
    db_session.add(definition)
    db_session.flush()
    node = ManagedPipelineNode(
        definition_id=definition.id,
        project_id=project.id,
        tenant_id=project.tenant_id,
        node_key="import",
        node_type="connector_sync",
        display_name="Import",
    )
    run = ManagedPipelineRun(
        project_id=project.id,
        tenant_id=project.tenant_id,
        definition_id=definition.id,
        definition_version=1,
        run_key=str(uuid.uuid4()),
        trigger_reason="manual",
        status="running",
    )
    db_session.add(node)
    db_session.add(run)
    db_session.flush()
    job = IngestionJob(
        project_id=project.id,
        tenant_id=project.tenant_id,
        connector_id=connector.id,
        started_by=admin_user.id,
        job_type="connector_sync",
        result_details={
            "dispatch_context": {
                "source": "managed_pipeline",
                "pipeline_run_id": str(run.id),
                "pipeline_node_key": node.node_key,
            }
        },
    )
    db_session.add(job)
    db_session.flush()
    run_node = ManagedPipelineRunNode(
        run_id=run.id,
        definition_id=definition.id,
        node_id=node.id,
        project_id=project.id,
        tenant_id=project.tenant_id,
        node_key=node.node_key,
        node_type=node.node_type,
        status="running",
        output_assets=[
            {
                "asset_kind": "ingestion_job",
                "asset_id": str(job.id),
                "connector_id": str(connector.id),
            }
        ],
    )
    db_session.add(run_node)
    db_session.commit()
    monkeypatch.setattr(resource_metering, "get_control_session", lambda: nullcontext(db_session))
    broker = Mock()
    message = _message(job)
    for _ in range(2):
        with pytest.raises(SkipMessage):
            resource_metering.ResourceMeteringMiddleware._defer(
                broker,
                message,
                message.options,
                AdmissionRefused("compute_ms", "concurrency_exhausted"),
            )
    db_session.refresh(run_node)
    assert run_node.counts["status_message"] == WAIT_MESSAGE
    from sqlalchemy import func
    from sqlmodel import select

    from backend.models.pipelines.runs import ManagedPipelineRunEvent

    count = db_session.exec(
        select(func.count())
        .select_from(ManagedPipelineRunEvent)
        .where(ManagedPipelineRunEvent.run_id == run.id)
    ).one()
    assert count == 1

    # A late deferral must not replace progress after the job has started.
    job.status = "running"
    run_node.counts = {"phase": "processing", "status_message": "Importing"}
    db_session.add(job)
    db_session.add(run_node)
    db_session.commit()
    from backend.workers.connectors.progress import update_pipeline_connector_progress

    update_pipeline_connector_progress(
        job_id=job.id,
        dispatch_context=job.result_details["dispatch_context"],
        counts={"status_message": WAIT_MESSAGE},
        phase="waiting_for_capacity",
        phase_label="Waiting for capacity",
        session_factory=lambda: nullcontext(db_session),
        require_pending_capacity=True,
    )
    db_session.refresh(run_node)
    assert run_node.counts["phase"] == "processing"

    # A pending job cannot report into a node linked to another connector.
    job.status = "pending"
    run_node.counts = {}
    run_node.output_assets = [
        {
            "asset_kind": "ingestion_job",
            "asset_id": str(job.id),
            "connector_id": str(uuid.uuid4()),
        }
    ]
    db_session.add(job)
    db_session.add(run_node)
    db_session.commit()
    update_pipeline_connector_progress(
        job_id=job.id,
        dispatch_context=job.result_details["dispatch_context"],
        counts={"status_message": WAIT_MESSAGE},
        phase="waiting_for_capacity",
        phase_label="Waiting for capacity",
        session_factory=lambda: nullcontext(db_session),
        require_pending_capacity=True,
    )
    db_session.refresh(run_node)
    assert run_node.counts == {}
