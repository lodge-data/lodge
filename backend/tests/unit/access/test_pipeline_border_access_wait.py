"""Access classification can finish after a pipeline seals its last output."""

import uuid
from unittest.mock import Mock

import pytest

from backend.models.base import utcnow
from backend.models.pipelines import ManagedPipelineRunNode
from backend.models.tables.tabular_ontology import TabularOntologyMaterializationRun
from backend.modules.managed_pipelines.graph.execution import ExecutionNode
from backend.modules.managed_pipelines.ontology import border
from backend.modules.managed_pipelines.runs import access_wait, finalization, streaming
from backend.tests.unit.ontology.test_pipeline_ontology_readiness import _pipeline, _ready_mapping


def _output(session, project, table_id):
    run = _pipeline(session, project)
    finished = utcnow()
    node = ManagedPipelineRunNode(
        tenant_id=project.tenant_id,
        project_id=project.id,
        run_id=run.id,
        definition_id=run.definition_id,
        node_key="publish",
        node_type="transform_run",
        status="succeeded",
        completed_at=finished,
        counts={"row_count": 10},
        output_assets=[{"asset_kind": "datatable", "asset_id": str(table_id)}],
    )
    session.add(node)
    session.flush()
    definitions = {"publish": ExecutionNode("publish", "transform_run", {}, [], True)}
    return run, node, definitions, finished


def test_finalization_waits_then_resumes_without_reexecuting_output(
    db_session, project, monkeypatch
):
    table, _mapping = _ready_mapping(db_session, project)
    run, node, definitions, finished = _output(db_session, project, table.id)
    receipt = list(node.output_assets)
    queued = Mock()
    monkeypatch.setattr(streaming, "enqueue_next_advance", queued)
    monkeypatch.setattr(border, "table_held", lambda *_a: True)

    finalization.finalize_run(db_session, run, definitions, now=utcnow())
    assert run.status == "running" and run.completed_at is None
    assert node.counts["phase"] == "waiting_for_access"
    assert node.output_assets == receipt
    assert run.aggregate_counts["nodes_running"] == 1
    assert not run.terminal_error_summary
    queued.assert_called_once()

    monkeypatch.setattr(access_wait, "table_held", lambda *_a: False)
    monkeypatch.setattr(border, "table_held", lambda *_a: False)
    access_wait.resume_access_waits(db_session, {node.node_key: node})
    assert node.status == "succeeded" and node.completed_at == finished
    assert node.counts == {"row_count": 10} and node.output_assets == receipt
    finalization.finalize_run(db_session, run, definitions, now=utcnow())
    child_id = next(x["asset_id"] for x in run.output_assets if x.get("mapping_id"))
    finalization.finalize_run(db_session, run, definitions, now=utcnow())
    assert next(x["asset_id"] for x in run.output_assets if x.get("mapping_id")) == child_id
    child = db_session.get(TabularOntologyMaterializationRun, uuid.UUID(child_id))
    child.status = "completed"
    child.completed_at = utcnow()
    db_session.add(child)
    db_session.flush()
    finalization.finalize_run(db_session, run, definitions, now=utcnow())
    assert run.status == "succeeded"


@pytest.mark.parametrize("refreshing", [False, True])
def test_missing_source_waits_only_with_confirmed_refresh(
    db_session, project, monkeypatch, refreshing
):
    run, node, definitions, _ = _output(db_session, project, uuid.uuid4())
    monkeypatch.setattr(access_wait, "table_held", lambda *_a: False)
    checks = iter([False, refreshing])
    monkeypatch.setattr(border, "table_held", lambda *_a: next(checks))
    monkeypatch.setattr(streaming, "enqueue_next_advance", Mock())
    finalization.finalize_run(db_session, run, definitions, now=utcnow())
    assert run.status == ("running" if refreshing else "blocked")
    if refreshing:
        assert not run.terminal_error_summary
        assert node.counts["phase"] == "waiting_for_access"
        assert not any(x.get("contract_blockers") for x in run.output_assets)
    else:
        assert "missing" in run.terminal_error_summary


def test_cancel_during_access_wait_stays_cancelled(db_session, project, monkeypatch):
    run, node, definitions, _ = _output(db_session, project, uuid.uuid4())
    access_wait.hold_for_access(node)
    monkeypatch.setattr("backend.core.jobs.cancel_flag.is_run_cancel_requested", lambda _id: True)
    probe = Mock(side_effect=AssertionError("cancel must not wait for access"))
    monkeypatch.setattr(border, "table_held", probe)
    finalization.finalize_run(db_session, run, definitions, now=utcnow())
    assert run.status == "cancelled" and run.completed_at is not None
    probe.assert_not_called()


def test_refresh_during_dispatch_rolls_back_partial_publication(db_session, project, monkeypatch):
    from sqlmodel import select

    from backend.modules.managed_pipelines.errors import ManagedPipelineAccessRefreshing

    table, mapping = _ready_mapping(db_session, project)
    run, node, definitions, _ = _output(db_session, project, table.id)
    monkeypatch.setattr(border, "table_held", lambda *_a: False)
    monkeypatch.setattr(streaming, "enqueue_next_advance", Mock())
    from backend.modules.ontology.projection.async_runs import (
        POST_COMMIT_MATERIALIZATION_DISPATCHES,
    )
    from backend.modules.ontology.tabular_mapping.property_index_recovery import (
        POST_COMMIT_PROPERTY_INDEX_DISPATCHES,
    )

    preserved = (uuid.uuid4(), None)
    db_session.info[POST_COMMIT_MATERIALIZATION_DISPATCHES] = {preserved}
    db_session.info[POST_COMMIT_PROPERTY_INDEX_DISPATCHES] = {preserved}
    dispatch = border.pipeline_border_ontology_dispatches

    def interrupted(*args, **kwargs):
        result = dispatch(*args, **kwargs)
        assert any(item.get("mapping_id") == str(mapping.id) for item in result)
        db_session.info[POST_COMMIT_PROPERTY_INDEX_DISPATCHES].add((uuid.uuid4(), None))
        raise ManagedPipelineAccessRefreshing("Project access is still updating")

    monkeypatch.setattr(border, "pipeline_border_ontology_dispatches", interrupted)
    finalization.finalize_run(db_session, run, definitions, now=utcnow())
    children = db_session.exec(
        select(TabularOntologyMaterializationRun).where(
            TabularOntologyMaterializationRun.mapping_id == mapping.id
        )
    ).all()
    assert not children
    assert run.status == "running" and node.counts["phase"] == "waiting_for_access"
    assert not any(item.get("mapping_id") for item in run.output_assets)
    assert db_session.info[POST_COMMIT_MATERIALIZATION_DISPATCHES] == {preserved}
    assert db_session.info[POST_COMMIT_PROPERTY_INDEX_DISPATCHES] == {preserved}
