"""Pipeline readiness uses immutable, scoped row-agent proof, never queue success."""

from __future__ import annotations

import copy
import uuid
from datetime import timedelta

import pytest

from backend.models.assets.graph_executions import AssetGraphExecution
from backend.models.base import utcnow
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.modules.assets import AssetKind
from backend.modules.managed_pipelines.ontology.row_agent_readiness import (
    advance_row_agent_request,
    cancel_row_agent_request,
    row_agent_request,
)
from backend.modules.ontology.asset_contracts.service import compile_ontology_contract
from backend.modules.ontology.tabular_mapping.projectors.agent_entity import (
    tabular_agent_entity_projector_id,
    tabular_agent_entity_write_scope,
)
from backend.tests.unit.ontology.test_pipeline_ontology_readiness import _pipeline, _ready_mapping


@pytest.fixture
def planned(db_session, project):
    table, _mapping = _ready_mapping(db_session, project)
    run = _pipeline(db_session, project)
    contract = compile_ontology_contract(
        db_session,
        project_id=project.id,
        source_asset_kind=AssetKind.DATATABLE,
        source_asset_id=table.id,
        target_asset_key="tabular_ontology",
    )
    evidence = row_agent_request(
        db_session, run=run, table=table, node_key="publish", contract=contract
    )
    return table, run, evidence


def _proof(session, table, evidence, status="completed", **updates):
    proof = OntologyProjectionRun(
        tenant_id=table.tenant_id,
        project_id=table.project_id,
        source_asset_kind="datatable",
        source_asset_id=table.id,
        projector_id=tabular_agent_entity_projector_id(table.id),
        write_scope=tabular_agent_entity_write_scope(table.id),
        status=status,
        metadata_json=copy.deepcopy(evidence["request_proof"]),
        completed_at=utcnow() if status != "running" else None,
        **updates,
    )
    session.add(proof)
    session.flush()
    return proof


def _queue(session, table, run, status="running"):
    row = AssetGraphExecution(
        tenant_id=table.tenant_id,
        asset_key="tabular_agent_entities",
        partition_key=str(table.id),
        dedupe_key=str(uuid.uuid4()),
        status=status,
        source=f"pipeline:{run.id}:{uuid.uuid4().hex[:16]}",
        attempts=1,
        last_started_at=utcnow(),
    )
    session.add(row)
    session.flush()
    return row


def test_exact_empty_completed_proof_survives_mutable_queue_reset(db_session, planned):
    table, run, evidence = planned
    proof = _proof(db_session, table, evidence)
    queue = _queue(db_session, table, run)
    result = advance_row_agent_request(db_session, run=run, evidence=evidence)
    assert result["status"] == "completed"
    assert result["asset_id"] == str(proof.id)
    queue.attempts += 1
    queue.last_started_at += timedelta(seconds=1)
    db_session.add(queue)
    assert advance_row_agent_request(db_session, run=run, evidence=result) == result


@pytest.mark.parametrize("status", ["failed", "blocked", "completed_with_errors"])
def test_newer_partial_proof_never_reuses_old_completed_outputs(db_session, planned, status):
    table, run, evidence = planned
    old = _proof(db_session, table, evidence)
    _proof(
        db_session, table, evidence, status=status, started_at=old.started_at + timedelta(seconds=1)
    )
    queue = _queue(db_session, table, run, status="succeeded")
    evidence.update(asset_graph_execution_id=str(queue.id), dispatched_request=True)
    result = advance_row_agent_request(db_session, run=run, evidence=evidence)
    assert result["status"] == "failed"
    assert status in result["reason"]


def test_current_source_proof_drift_fails_instead_of_queue_success(db_session, planned):
    table, run, evidence = planned
    _proof(db_session, table, evidence)
    table.pk_columns = ["changed_identity"]
    db_session.add(table)
    assert advance_row_agent_request(db_session, run=run, evidence=evidence)["status"] == "failed"


def test_shared_running_queue_is_not_reset_or_cancelled_by_waiter(db_session, project, planned):
    table, owner, evidence = planned
    queue = _queue(db_session, table, owner)
    evidence["queue_owner"] = queue.source
    waiter = _pipeline(db_session, project)
    result = advance_row_agent_request(db_session, run=waiter, evidence=evidence)
    assert result["status"] == "running"
    assert queue.attempts == 1
    waiter.output_assets = [result]
    db_session.add(waiter)
    db_session.flush()
    cancel_row_agent_request(db_session, run=waiter, evidence=result)
    assert queue.cancel_requested_at is None
    cancel_row_agent_request(db_session, run=owner, evidence=result)
    assert queue.cancel_requested_at is None
    waiter.status = "cancelled"
    db_session.add(waiter)
    db_session.flush()
    cancel_row_agent_request(db_session, run=owner, evidence=result)
    assert queue.cancel_requested_at is not None


def test_actual_ontology_node_waits_for_row_agent_proof(db_session, project, monkeypatch):
    from sqlmodel import select

    from backend.models.knowledge.ontology_projection_policies import OntologyProjectionPolicy
    from backend.models.pipelines import ManagedPipelineRunNode
    from backend.modules.managed_pipelines.datatable_materialization_runtime import (
        dispatch_datatable_materialization_node,
    )
    from backend.modules.managed_pipelines.graph.execution import ExecutionNode, dependencies_ready
    from backend.modules.managed_pipelines.ontology.readiness_nodes import reconcile_node_readiness

    table, mapping = _ready_mapping(db_session, project)
    mapping.status = "inactive"
    db_session.add(mapping)
    policy = db_session.exec(
        select(OntologyProjectionPolicy).where(OntologyProjectionPolicy.source_asset_id == table.id)
    ).one()
    policy.metadata_json = {
        **policy.metadata_json,
        "tabular_entity_projection_mode": "agent_rows",
        "agent_entity_types": ["basketball_team"],
    }
    db_session.add(policy)
    monkeypatch.setattr(
        "backend.modules.ontology.asset_contracts.service.has_active_agent", lambda _: True
    )
    run = _pipeline(db_session, project)
    node = ManagedPipelineRunNode(
        tenant_id=project.tenant_id,
        project_id=project.id,
        run_id=run.id,
        definition_id=run.definition_id,
        node_key="publish",
        node_type="datatable_materialization",
        status="pending",
    )
    db_session.add(node)
    db_session.flush()
    definition = ExecutionNode(
        "publish",
        "datatable_materialization",
        {"datatable_id": str(table.id), "mode": "ontology"},
        [],
        True,
    )
    dispatch_datatable_materialization_node(
        db_session,
        project=project,
        definition_node=definition,
        run_node=node,
        run_nodes={"publish": node},
        actor_id=None,
        now=utcnow(),
    )
    dependent = ExecutionNode("consume", "transform_run", {}, [{"node_key": "publish"}], True)
    assert node.status == "running"
    assert not dependencies_ready(dependent, {"publish": node})
    evidence = next(item for item in node.output_assets if item.get("request_proof"))
    queue = db_session.get(AssetGraphExecution, uuid.UUID(evidence["asset_graph_execution_id"]))
    queue.status = "succeeded"
    db_session.add(queue)
    _proof(db_session, table, evidence)
    reconcile_node_readiness(db_session, run, node, utcnow())
    assert node.status == "succeeded"
    assert dependencies_ready(dependent, {"publish": node})


@pytest.mark.parametrize("change", ["unobserved_start", "new_owner", "pending_trigger"])
def test_cancel_uses_owned_enqueue_generation_before_first_observed_attempt(
    db_session, planned, change
):
    table, owner, evidence = planned
    queue = _queue(db_session, table, owner)
    evidence.update(asset_graph_execution_id=str(queue.id), queue_owner=queue.source)
    if change == "new_owner":
        queue.source = "sensor"
    elif change == "pending_trigger":
        queue.pending_trigger_event_at = utcnow()
    db_session.add(queue)
    cancel_row_agent_request(db_session, run=owner, evidence=evidence)
    assert (queue.cancel_requested_at is not None) == (change == "unobserved_start")


def test_branch_run_cannot_admit_inherited_main_table_row_agent(db_session, planned):
    from backend.modules.managed_pipelines.service import ManagedPipelineValidationError

    table, run, evidence = planned
    run.project_branch_id = uuid.uuid4()
    with pytest.raises(ManagedPipelineValidationError, match="Main only"):
        row_agent_request(db_session, run=run, table=table, node_key="publish", contract=None)


def test_queue_success_without_exact_projection_proof_is_failure(db_session, planned):
    table, run, evidence = planned
    queue = _queue(db_session, table, run, status="succeeded")
    evidence.update(
        asset_graph_execution_id=str(queue.id), dispatched_request=True, queue_owner=queue.source
    )
    result = advance_row_agent_request(db_session, run=run, evidence=evidence)
    assert result["status"] == "failed"
    assert "without the required completed ontology proof" in result["reason"]


def test_absent_queue_lookup_serializes_concurrent_admission(engine):
    from concurrent.futures import ThreadPoolExecutor, TimeoutError
    from threading import Event

    from sqlmodel import Session

    from backend.models.pipelines import ManagedPipelineRun
    from backend.models.tables.data_tables import DataTable
    from backend.modules.managed_pipelines.ontology.row_agent_readiness import _execution

    table = DataTable(
        id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        display_name="Concurrent",
        pg_table_name="concurrent",
    )
    run = ManagedPipelineRun(
        id=uuid.uuid4(),
        project_id=table.project_id,
        definition_id=uuid.uuid4(),
        definition_version=1,
        run_key=str(uuid.uuid4()),
        trigger_reason="manual",
    )
    started = Event()
    queue_id = uuid.uuid4()

    def lookup_second():
        with Session(engine) as session:
            started.set()
            row = _execution(session, run, table)
            return None if row is None else (row.id, row.source)

    with Session(engine) as first:
        assert _execution(first, run, table) is None
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(lookup_second)
            assert started.wait(2)
            try:
                with pytest.raises(TimeoutError):
                    future.result(timeout=0.1)
            finally:
                first.add(
                    AssetGraphExecution(
                        id=queue_id,
                        asset_key="tabular_agent_entities",
                        partition_key=str(table.id),
                        dedupe_key=str(uuid.uuid4()),
                        source="first-owner",
                    )
                )
                first.commit()
            assert future.result(timeout=5) == (queue_id, "first-owner")
        first.delete(first.get(AssetGraphExecution, queue_id))
        first.commit()
