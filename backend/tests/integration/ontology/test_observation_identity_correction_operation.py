from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from sqlmodel import Session, col, select

from backend.core.agent.ontology_operation_control_tool import ControlOntologyOperationTool
from backend.core.agent.ontology_operation_tools import ProposeOntologyOperationTool
from backend.core.agent.provenance import provenance_emitted
from backend.core.runtime import Claimed
from backend.models.communications.conversations import Conversation
from backend.models.knowledge.ontology_operation_executions import OntologyOperationExecution
from backend.models.knowledge.ontology_operations import OntologyOperationRun
from backend.models.knowledge.operation_progress import OperationProgress
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.ontology.hive.observations import ingest_hive_observations
from backend.modules.ontology.operations.errors import OperationValidationError
from backend.modules.ontology.operations.execution_worker import (
    claim_operation_execution,
    execute_claimed_operation,
)
from backend.modules.ontology.operations.observation_identity_correction import OPERATION_KIND
from backend.tests.integration.network.test_spatial_identity_corrections import _observation
from backend.tests.integration.network.test_spatial_placements import _ready_room_model
from backend.tests.integration.ontology.observation_identity_correction_helpers import (
    agent_context,
    correction_operation_type,
    correction_parameters,
    enable_operation_host,
    entity,
    identity_for_track,
    instant,
    local_progress_writer,
    queued_correction_operation,
)

pytestmark = pytest.mark.usefixtures("acting_admin", "native_scratch_for_small_tests")


def test_observation_correction_runs_through_governed_worker(
    db_session: Session,
    project: Project,
    admin_user,
    session_factory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    room, _model = _ready_room_model(db_session, project)
    result = ingest_hive_observations(
        db_session,
        project_id=project.id,
        actor_id=project.owner_id,
        observations=[
            _observation("mug-a", "Mug A", "track-a-1", instant(21), room.id, 1.0),
            _observation("mug-b", "Mug B", "track-b-1", instant(21), room.id, 2.0),
        ],
    )
    enable_operation_host(db_session, project)
    original = entity(db_session, project, "Mug A")
    operation = correction_operation_type(
        db_session,
        project=project,
        actor_id=admin_user.id,
    )
    conversation = Conversation(
        tenant_id=project.tenant_id,
        project_id=project.id,
        user_id=admin_user.id,
        title="Correct camera identity",
    )
    db_session.add(conversation)
    db_session.commit()
    propose = ProposeOntologyOperationTool(
        session_factory,
        project.id,
        user_id=admin_user.id,
    )
    propose.set_invocation_context(agent_context(conversation, propose.name(), admin_user.id))
    proposed = propose._execute_sync(
        {
            "operation_type_id": operation.name,
            "target_entity_id": str(original.id),
            "parameters": correction_parameters(result.datatable_id, result.mapping_id),
            "source_refs": [{"kind": "datatable", "id": str(result.datatable_id)}],
            "rationale": "Camera evidence resolves track-a-1 to Mug B.",
        }
    )
    assert proposed["ok"] is True
    assert provenance_emitted(proposed) is True
    run = db_session.get(OntologyOperationRun, uuid.UUID(proposed["operation_run"]["id"]))
    assert run is not None and run.status == "approved"

    import backend.workers.ontology_operations as worker

    monkeypatch.setattr(worker.run_ontology_operation_execution, "send", lambda *_a, **_k: None)
    control = ControlOntologyOperationTool(
        session_factory,
        project.id,
        user_id=admin_user.id,
    )
    control.set_invocation_context(agent_context(conversation, control.name(), admin_user.id))
    controlled = control._execute_sync({"operation_run_id": str(run.id), "action": "execute"})
    assert controlled["ok"] is True
    assert provenance_emitted(controlled) is True
    assert controlled["operation_run"]["status"] == "executing"
    execution = db_session.exec(
        select(OntologyOperationExecution).where(
            col(OntologyOperationExecution.operation_run_id) == run.id
        )
    ).one()

    from backend.modules.ontology.operations import observation_identity_correction as adapter

    monkeypatch.setattr(adapter, "report_progress", local_progress_writer(db_session))

    claim = claim_operation_execution(db_session, execution_id=execution.id)
    assert isinstance(claim, Claimed)
    db_session.commit()
    execute_claimed_operation(
        db_session,
        execution_id=execution.id,
        lease_token=claim.lease_token,
        lease_check=lambda: None,
        prepare_terminalization=lambda: None,
    )
    db_session.refresh(run)
    db_session.refresh(execution)
    progress = db_session.exec(
        select(OperationProgress).where(col(OperationProgress.operation_id) == run.id)
    ).one()
    table = db_session.get(DataTable, result.datatable_id)
    assert table is not None

    assert run.status == "succeeded"
    assert execution.status == "succeeded"
    assert execution.work_units_done > 0
    assert execution.checkpoint["stage"] == "audit_recorded"
    assert progress.status == "completed"
    assert progress.stages_completed > 0
    assert identity_for_track(db_session, table) == "mug-b"
    correction = run.result[OPERATION_KIND]
    assert correction["corrected_entity_id"] is not None
    assert correction["corrected_row_count"] == 1


def test_governed_cancellation_rolls_back_uncommitted_correction(
    db_session: Session,
    project: Project,
    admin_user,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.modules.ontology import operation_progress as progress_module

    room, _model = _ready_room_model(db_session, project)
    result = ingest_hive_observations(
        db_session,
        project_id=project.id,
        actor_id=project.owner_id,
        observations=[
            _observation("mug-a", "Mug A", "track-a-1", instant(22), room.id, 1.0),
            _observation("mug-b", "Mug B", "track-b-1", instant(22), room.id, 2.0),
        ],
    )
    enable_operation_host(db_session, project)
    run, execution = queued_correction_operation(
        db_session,
        project=project,
        actor_id=admin_user.id,
        target=entity(db_session, project, "Mug A"),
        datatable_id=result.datatable_id,
        mapping_id=result.mapping_id,
        monkeypatch=monkeypatch,
    )
    table = db_session.get(DataTable, result.datatable_id)
    assert table is not None
    original_transaction_id = table.live_transaction_id
    claim = claim_operation_execution(db_session, execution_id=execution.id)
    assert isinstance(claim, Claimed)
    db_session.commit()

    original_stage = progress_module.OperationProgressReporter.stage
    cancellation_requested = False

    def cancel_after_source_write(reporter, stage: str) -> None:
        nonlocal cancellation_requested
        original_stage(reporter, stage)
        if stage != "source_transaction_written" or cancellation_requested:
            return
        cancellation_requested = True
        run.cancel_requested_at = datetime.now(timezone.utc)
        execution.cancel_requested_at = run.cancel_requested_at
        db_session.add(run)
        db_session.add(execution)
        db_session.flush()

    monkeypatch.setattr(
        progress_module.OperationProgressReporter,
        "stage",
        cancel_after_source_write,
    )
    execute_claimed_operation(
        db_session,
        execution_id=execution.id,
        lease_token=claim.lease_token,
        lease_check=lambda: None,
        prepare_terminalization=lambda: None,
    )
    db_session.expire_all()
    run = db_session.get(OntologyOperationRun, run.id)
    execution = db_session.get(OntologyOperationExecution, execution.id)
    table = db_session.get(DataTable, result.datatable_id)
    assert run is not None and execution is not None and table is not None

    assert cancellation_requested is True
    assert run.status == "cancelled"
    assert execution.status == "cancelled"
    assert table.live_transaction_id == original_transaction_id
    assert identity_for_track(db_session, table) == "mug-a"


def test_observation_correction_rejects_target_that_does_not_own_expected_identity(
    db_session: Session,
    project: Project,
    admin_user,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    room, _model = _ready_room_model(db_session, project)
    result = ingest_hive_observations(
        db_session,
        project_id=project.id,
        actor_id=project.owner_id,
        observations=[
            _observation("mug-a", "Mug A", "track-a-1", instant(23), room.id, 1.0),
            _observation("mug-b", "Mug B", "track-b-1", instant(23), room.id, 2.0),
        ],
    )
    enable_operation_host(db_session, project)

    with pytest.raises(
        OperationValidationError,
        match="target is not the currently materialized entity",
    ):
        queued_correction_operation(
            db_session,
            project=project,
            actor_id=admin_user.id,
            target=entity(db_session, project, "Mug B"),
            datatable_id=result.datatable_id,
            mapping_id=result.mapping_id,
            monkeypatch=monkeypatch,
        )


def test_observation_correction_requires_its_source_table_as_evidence(
    db_session: Session,
    project: Project,
    admin_user,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    room, _model = _ready_room_model(db_session, project)
    result = ingest_hive_observations(
        db_session,
        project_id=project.id,
        actor_id=project.owner_id,
        observations=[
            _observation("mug-a", "Mug A", "track-a-1", instant(19), room.id, 1.0),
            _observation("mug-b", "Mug B", "track-b-1", instant(19), room.id, 2.0),
        ],
    )
    enable_operation_host(db_session, project)

    with pytest.raises(
        OperationValidationError,
        match="must cite its datatable_id",
    ):
        queued_correction_operation(
            db_session,
            project=project,
            actor_id=admin_user.id,
            target=entity(db_session, project, "Mug A"),
            datatable_id=result.datatable_id,
            mapping_id=result.mapping_id,
            source_refs=[],
            monkeypatch=monkeypatch,
        )


def test_worker_failure_is_terminal_and_preserves_the_source_head(
    db_session: Session,
    project: Project,
    admin_user,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    room, _model = _ready_room_model(db_session, project)
    result = ingest_hive_observations(
        db_session,
        project_id=project.id,
        actor_id=project.owner_id,
        observations=[
            _observation("mug-a", "Mug A", "track-a-1", instant(20), room.id, 1.0),
            _observation("mug-b", "Mug B", "track-b-1", instant(20), room.id, 2.0),
        ],
    )
    enable_operation_host(db_session, project)
    run, execution = queued_correction_operation(
        db_session,
        project=project,
        actor_id=admin_user.id,
        target=entity(db_session, project, "Mug A"),
        datatable_id=result.datatable_id,
        mapping_id=result.mapping_id,
        expected_row_count=2,
        monkeypatch=monkeypatch,
    )
    table = db_session.get(DataTable, result.datatable_id)
    assert table is not None
    original_transaction_id = table.live_transaction_id
    claim = claim_operation_execution(db_session, execution_id=execution.id)
    assert isinstance(claim, Claimed)
    db_session.commit()

    execute_claimed_operation(
        db_session,
        execution_id=execution.id,
        lease_token=claim.lease_token,
        lease_check=lambda: None,
        prepare_terminalization=lambda: None,
    )
    db_session.expire_all()
    run = db_session.get(OntologyOperationRun, run.id)
    execution = db_session.get(OntologyOperationExecution, execution.id)
    table = db_session.get(DataTable, result.datatable_id)
    assert run is not None and execution is not None and table is not None
    progress = db_session.exec(
        select(OperationProgress).where(col(OperationProgress.operation_id) == run.id)
    ).one()

    assert run.status == "failed"
    assert execution.status == "failed"
    assert "matched 1 rows; expected exactly 2" in (run.error or "")
    assert progress.status == "failed"
    assert table.live_transaction_id == original_transaction_id
    assert identity_for_track(db_session, table) == "mug-a"
