"""A pipeline dependency requires durable ontology output, not an enqueue receipt."""

from __future__ import annotations

import uuid
from datetime import timedelta

import pytest

from backend.models.base import utcnow
from backend.models.pipelines import ManagedPipelineDefinition, ManagedPipelineRun
from backend.models.tables.tabular_ontology import TabularOntologyMaterializationRun
from backend.modules.managed_pipelines.ontology.readiness import (
    advance_mapping_request,
    cancel_owned_requests,
    mapping_request,
)
from backend.modules.ontology.projection import materialization_baseline as baseline
from backend.tests.unit.tabular.test_materialization_baseline import _history
from backend.tests.unit.tabular.test_tabular_materialization_async_runs import _table_and_mapping


def _source_mapping(session, project):
    from backend.models.tables.transactions import DataTableTransaction

    table, mapping = _table_and_mapping(session, project)
    tx = DataTableTransaction(
        tenant_id=project.tenant_id,
        datatable_id=table.id,
        transaction_type="snapshot",
        parquet_object_key="readiness/source.parquet",
        idempotency_key=str(uuid.uuid4()),
        committed_at=utcnow(),
    )
    session.add(tx)
    session.flush()
    table.live_transaction_id = tx.id
    session.add(table)
    session.flush()
    return table, mapping


def _pipeline(session, project):
    definition = ManagedPipelineDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"Ontology completion {uuid.uuid4()}",
        status="active",
    )
    session.add(definition)
    session.flush()
    run = ManagedPipelineRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        definition_id=definition.id,
        definition_version=1,
        run_key=str(uuid.uuid4()),
        trigger_reason="manual",
        status="running",
    )
    session.add(run)
    session.flush()
    return run


def test_queued_receipt_waits_until_actual_child_completes(db_session, project):
    table, mapping = _source_mapping(db_session, project)
    run = _pipeline(db_session, project)
    planned = mapping_request(
        db_session, run=run, table=table, mapping=mapping, node_key="publish", metadata={}
    )
    pending = advance_mapping_request(db_session, run=run, evidence=planned)
    assert pending["status"] == "running"
    repeated = advance_mapping_request(db_session, run=run, evidence=pending)
    assert repeated["asset_id"] == pending["asset_id"]
    child = db_session.get(TabularOntologyMaterializationRun, uuid.UUID(pending["asset_id"]))
    child.status = "completed"
    child.completed_at = utcnow() + timedelta(seconds=1)
    db_session.add(child)
    db_session.flush()
    done = advance_mapping_request(db_session, run=run, evidence=pending)
    assert done["status"] == "completed"


@pytest.mark.parametrize("status", ["failed", "cancelled", "completed_with_errors"])
def test_terminal_failure_is_not_ontology_ready(db_session, project, status):
    table, mapping = _source_mapping(db_session, project)
    run = _pipeline(db_session, project)
    pending = advance_mapping_request(
        db_session,
        run=run,
        evidence=mapping_request(
            db_session, run=run, table=table, mapping=mapping, node_key="publish", metadata={}
        ),
    )
    child = db_session.get(TabularOntologyMaterializationRun, uuid.UUID(pending["asset_id"]))
    child.status = status
    child.completed_at = utcnow()
    db_session.add(child)
    db_session.flush()
    assert advance_mapping_request(db_session, run=run, evidence=pending)["status"] in {
        "failed",
        "cancelled",
    }


@pytest.mark.parametrize("changed", ["version", "schema_fingerprint", "mapping_config"])
def test_changed_mapping_fails_frozen_request(db_session, project, changed):
    table, mapping = _source_mapping(db_session, project)
    run = _pipeline(db_session, project)
    planned = mapping_request(
        db_session, run=run, table=table, mapping=mapping, node_key="publish", metadata={}
    )
    setattr(
        mapping,
        changed,
        {"extra": True}
        if changed == "mapping_config"
        else 2
        if changed == "version"
        else "changed",
    )
    db_session.add(mapping)
    db_session.flush()
    result = advance_mapping_request(db_session, run=run, evidence=planned)
    assert result["status"] == "failed" and "changed" in result["reason"]


def test_cancel_does_not_cancel_shared_materialization(db_session, project):
    table, mapping = _source_mapping(db_session, project)
    owner = _pipeline(db_session, project)
    other = _pipeline(db_session, project)
    first = advance_mapping_request(
        db_session,
        run=owner,
        evidence=mapping_request(
            db_session, run=owner, table=table, mapping=mapping, node_key="publish", metadata={}
        ),
    )
    shared = advance_mapping_request(
        db_session,
        run=other,
        evidence=mapping_request(
            db_session, run=other, table=table, mapping=mapping, node_key="publish", metadata={}
        ),
    )
    assert shared["asset_id"] == first["asset_id"]
    child = db_session.get(TabularOntologyMaterializationRun, uuid.UUID(first["asset_id"]))
    other.output_assets = [shared]
    db_session.add(other)
    db_session.flush()
    cancel_owned_requests(db_session, run=other, assets=[shared])
    assert child.cancel_requested_at is None
    cancel_owned_requests(db_session, run=owner, assets=[first])
    assert child.cancel_requested_at is None
    other.status = "cancelled"
    db_session.add(other)
    db_session.flush()
    cancel_owned_requests(db_session, run=owner, assets=[first])
    assert child.status == "cancelled"


def test_distinct_pipeline_run_attribution_keeps_certified_delta_baseline(db_session, project):
    table, mapping, prior, current = _history(db_session, project)
    for item in (prior, current):
        item.execution_options = {
            "include_inferred_relationships": False,
            "trigger_kind": "pipeline",
            "materialization_context": {
                "producer_kind": "managed_pipeline",
                "producer_id": str(uuid.uuid4()),
                "managed_pipeline_run_id": str(uuid.uuid4()),
                "managed_pipeline_run_node_id": str(uuid.uuid4()),
                "managed_pipeline_node_key": "publish",
                "policy_guard": "retained",
            },
        }
        db_session.add(item)
    db_session.flush()
    assert (
        baseline.certified_incremental_baseline(
            db_session, run=current, mapping=mapping, datatable=table
        ).id
        == prior.id
    )
    current.execution_options = {
        **current.execution_options,
        "materialization_context": {
            **current.execution_options["materialization_context"],
            "policy_guard": "different",
        },
    }
    db_session.add(current)
    db_session.flush()
    assert (
        baseline.certified_incremental_baseline(
            db_session, run=current, mapping=mapping, datatable=table
        )
        is None
    )


def _ready_mapping(session, project):
    from backend.models.knowledge.identity_resolution import EntityResolutionContract
    from backend.models.knowledge.ontology_projection_policies import OntologyProjectionPolicy
    from backend.modules.ontology.tabular_mapping import schema_fingerprint

    table, mapping = _source_mapping(session, project)
    fingerprint = schema_fingerprint(table)
    mapping.schema_fingerprint = fingerprint
    mapping.mapping_config = {**mapping.mapping_config, "schema_fingerprint": fingerprint}
    session.add(mapping)
    session.add(
        OntologyProjectionPolicy(
            tenant_id=project.tenant_id,
            project_id=project.id,
            source_asset_kind="datatable",
            source_asset_id=table.id,
            target_asset_key="tabular_ontology",
            mode="terminal_only",
            metadata_json={"ontology_contract_mode": "entities_only"},
        )
    )
    session.add(
        EntityResolutionContract(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name="basketball_team",
            enabled=True,
        )
    )
    session.flush()
    return table, mapping


@pytest.mark.parametrize("mode", ["ontology", "reference"])
def test_actual_table_node_keeps_dependent_blocked_until_child_completion(
    db_session, project, mode
):
    from backend.models.pipelines import ManagedPipelineRunNode
    from backend.modules.managed_pipelines.datatable_materialization_runtime import (
        dispatch_datatable_materialization_node,
    )
    from backend.modules.managed_pipelines.graph.execution import ExecutionNode, dependencies_ready
    from backend.modules.managed_pipelines.ontology.readiness_nodes import reconcile_node_readiness

    table, mapping = _ready_mapping(db_session, project)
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
        {"datatable_id": str(table.id), "mode": mode},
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
    if mode == "reference":
        assert node.status == "succeeded"
        assert not any(item.get("mapping_id") for item in node.output_assets)
        return
    assert node.status == "running" and node.completed_at is None
    dependent = ExecutionNode("consume", "transform_run", {}, [{"node_key": "publish"}], True)
    assert not dependencies_ready(dependent, {"publish": node})
    child_id = next(
        item["asset_id"] for item in node.output_assets if item.get("mapping_id") == str(mapping.id)
    )
    child = db_session.get(TabularOntologyMaterializationRun, uuid.UUID(child_id))
    assert child.status == "queued"
    child.status = "completed"
    child.completed_at = utcnow()
    db_session.add(child)
    db_session.flush()
    reconcile_node_readiness(db_session, run, node, utcnow())
    assert node.status == "succeeded"
    assert dependencies_ready(dependent, {"publish": node})


@pytest.mark.parametrize("policy_changes", [False, True])
def test_actual_pipeline_finalization_waits_without_redispatch(db_session, project, policy_changes):
    from backend.models.pipelines import ManagedPipelineRunNode
    from backend.modules.managed_pipelines.freshness.sweeps import _ontology_projection_status
    from backend.modules.managed_pipelines.graph.execution import ExecutionNode
    from backend.modules.managed_pipelines.runs.finalization import finalize_run

    table, mapping = _ready_mapping(db_session, project)
    run = _pipeline(db_session, project)
    node = ManagedPipelineRunNode(
        tenant_id=project.tenant_id,
        project_id=project.id,
        run_id=run.id,
        definition_id=run.definition_id,
        node_key="transform",
        node_type="transform_run",
        status="succeeded",
        output_assets=[{"asset_kind": "datatable", "asset_id": str(table.id)}],
    )
    db_session.add(node)
    db_session.flush()
    definitions = {"transform": ExecutionNode("transform", "transform_run", {}, [], True)}
    finalize_run(db_session, run, definitions, now=utcnow())
    assert run.status == "running" and run.completed_at is None
    assert _ontology_projection_status(db_session, run).status.value == "stale"
    child_id = next(
        item["asset_id"] for item in run.output_assets if item.get("mapping_id") == str(mapping.id)
    )
    if policy_changes:
        from sqlmodel import select

        from backend.models.knowledge.ontology_projection_policies import OntologyProjectionPolicy

        policy = db_session.exec(
            select(OntologyProjectionPolicy).where(
                OntologyProjectionPolicy.source_asset_id == table.id
            )
        ).one()
        policy.metadata_json = {**policy.metadata_json, "future_policy_input": "changed"}
        db_session.add(policy)
        db_session.flush()
        finalize_run(db_session, run, definitions, now=utcnow())
        assert run.status == "failed" and "policy changed" in run.terminal_error_summary
        assert _ontology_projection_status(db_session, run).status.value == "failed"
        return
    finalize_run(db_session, run, definitions, now=utcnow())
    assert (
        next(
            item["asset_id"]
            for item in run.output_assets
            if item.get("mapping_id") == str(mapping.id)
        )
        == child_id
    )
    child = db_session.get(TabularOntologyMaterializationRun, uuid.UUID(child_id))
    child.status = "completed"
    child.completed_at = utcnow()
    db_session.add(child)
    db_session.flush()
    finalize_run(db_session, run, definitions, now=utcnow())
    assert run.status == "succeeded" and run.completed_at is not None
    assert _ontology_projection_status(db_session, run).status.value == "fresh"


def test_older_active_request_finishing_does_not_release_new_request(db_session, project):
    from backend.modules.ontology.projection.async_runs import enqueue_materialization_run

    table, mapping = _source_mapping(db_session, project)
    run = _pipeline(db_session, project)
    older = enqueue_materialization_run(
        db_session, mapping=mapping, datatable=table, tenant_id=project.tenant_id, actor_id=None
    )
    db_session.flush()
    planned = mapping_request(
        db_session, run=run, table=table, mapping=mapping, node_key="publish", metadata={}
    )
    pending = advance_mapping_request(db_session, run=run, evidence=planned)
    assert pending["asset_id"] == str(older.id) and pending["status"] == "running"
    older.status = "completed"
    older.completed_at = utcnow()
    db_session.add(older)
    db_session.flush()
    pending = advance_mapping_request(db_session, run=run, evidence=pending)
    assert pending["asset_id"] != str(older.id) and pending["status"] == "running"


def test_disabled_policy_records_explicit_no_work_outcome(db_session, project):
    from backend.models.knowledge.ontology_projection_policies import OntologyProjectionPolicy
    from backend.modules.managed_pipelines.ontology.readiness import prepare_table_requests

    table, mapping = _source_mapping(db_session, project)
    run = _pipeline(db_session, project)
    db_session.add(
        OntologyProjectionPolicy(
            tenant_id=project.tenant_id,
            project_id=project.id,
            source_asset_kind="datatable",
            source_asset_id=table.id,
            target_asset_key="tabular_ontology",
            mode="disabled",
        )
    )
    db_session.flush()
    result = prepare_table_requests(db_session, run=run, table=table, node_key="publish")
    assert (
        len(result) == 1
        and result[0]["status"] == "completed"
        and "disabled" in result[0]["reason"]
    )


def test_foreign_child_receipt_cannot_satisfy_frozen_mapping(db_session, project):
    table, mapping = _source_mapping(db_session, project)
    other_table, other_mapping = _source_mapping(db_session, project)
    run = _pipeline(db_session, project)
    planned = mapping_request(
        db_session, run=run, table=table, mapping=mapping, node_key="publish", metadata={}
    )
    other = advance_mapping_request(
        db_session,
        run=run,
        evidence=mapping_request(
            db_session,
            run=run,
            table=other_table,
            mapping=other_mapping,
            node_key="other",
            metadata={},
        ),
    )
    result = advance_mapping_request(
        db_session, run=run, evidence={**planned, "asset_id": other["asset_id"]}
    )
    assert result["status"] == "failed" and "scope" in result["reason"]


@pytest.mark.parametrize("shared", [False, True])
def test_finalization_late_cancel_cancels_owned_child_and_retains_receipt(
    db_session, project, monkeypatch, shared
):
    from backend.modules.managed_pipelines.runs.finalization import finalize_run

    table, mapping = _source_mapping(db_session, project)
    run = _pipeline(db_session, project)
    planned = mapping_request(
        db_session, run=run, table=table, mapping=mapping, node_key="publish", metadata={}
    )
    receipt = advance_mapping_request(db_session, run=run, evidence=planned)
    run.output_assets = [receipt]
    db_session.add(run)
    if shared:
        waiter = _pipeline(db_session, project)
        waiter.output_assets = [receipt]
        db_session.add(waiter)
    db_session.flush()
    monkeypatch.setattr("backend.core.jobs.cancel_flag.is_run_cancel_requested", lambda _: True)
    finalize_run(db_session, run, {}, now=utcnow())
    child = db_session.get(TabularOntologyMaterializationRun, uuid.UUID(receipt["asset_id"]))
    assert run.status == "cancelled"
    assert (child.cancel_requested_at is not None) == (not shared)
    assert any(item.get("asset_id") == str(child.id) for item in run.output_assets)


def _request_publish(session, run, table, mapping):
    return advance_mapping_request(
        session,
        run=run,
        evidence=mapping_request(
            session, run=run, table=table, mapping=mapping, node_key="publish", metadata={}
        ),
    )


def test_a_pipeline_cancelling_its_own_child_leaves_the_mapping_free_to_refresh(
    db_session, project
):
    from backend.modules.ontology.projection.async_runs import enqueue_materialization_run

    table, mapping = _source_mapping(db_session, project)
    owner = _pipeline(db_session, project)
    first = _request_publish(db_session, owner, table, mapping)
    child = db_session.get(TabularOntologyMaterializationRun, uuid.UUID(first["asset_id"]))

    cancel_owned_requests(db_session, run=owner, assets=[first])

    assert child.status == "cancelled"
    assert child.cancel_requested_at is not None
    assert "pipeline run that asked for it stopped" in (child.error or "")
    owner.status = "failed"
    db_session.add(owner)
    db_session.flush()
    retried = _request_publish(db_session, _pipeline(db_session, project), table, mapping)
    assert retried["status"] != "failed", retried.get("reason")
    assert retried["asset_id"] != first["asset_id"]
    scheduled = enqueue_materialization_run(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=None,
        trigger_kind="scheduled",
    )
    assert str(scheduled.id) == retried["asset_id"]
