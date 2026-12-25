from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from sqlmodel import Session, select

from backend.models.assets.edges import AssetEdge
from backend.models.pipelines.definitions import ManagedPipelineDefinition
from backend.models.pipelines.enums import ManagedPipelineRunStatus
from backend.models.pipelines.runs import ManagedPipelineRun, ManagedPipelineRunNode
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.assets import AssetKind
from backend.modules.managed_pipelines.runs.finalization import (
    _aggregate_node_results,
    _set_terminal_status,
    finalize_run,
)

pytestmark = pytest.mark.unit


def _run() -> ManagedPipelineRun:
    return ManagedPipelineRun(
        id=uuid.uuid4(),
        definition_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        run_key=f"run-{uuid.uuid4()}",
        definition_version=1,
        trigger_reason="manual",
        status=ManagedPipelineRunStatus.RUNNING.value,
    )


def _node(
    status: ManagedPipelineRunStatus,
    *,
    message: str | None = None,
) -> ManagedPipelineRunNode:
    return ManagedPipelineRunNode(
        id=uuid.uuid4(),
        run_id=uuid.uuid4(),
        definition_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        node_key=f"node-{uuid.uuid4()}",
        node_type="connector_sync",
        status=status.value,
        error_samples=[{"message": message}] if message else [],
    )


def test_failed_node_does_not_terminalize_run_while_siblings_are_open() -> None:
    run = _run()
    nodes = [
        _node(ManagedPipelineRunStatus.FAILED, message="upstream rejected one source"),
        _node(ManagedPipelineRunStatus.RUNNING),
    ]
    _output_assets, aggregate_counts = _aggregate_node_results(nodes)

    _set_terminal_status(
        run,
        nodes,
        aggregate_counts,
        border_blockers=[],
        now=datetime.now(timezone.utc),
    )

    assert run.status == ManagedPipelineRunStatus.RUNNING.value
    assert run.completed_at is None
    assert run.terminal_error_summary is None


def test_failed_node_terminalizes_run_after_all_siblings_close() -> None:
    run = _run()
    long_error = (
        "attached workbook is malformed, so no rows can be inspected without "
        "fabricating validated mappings. "
        + "x" * 600
    )
    nodes = [
        _node(ManagedPipelineRunStatus.FAILED, message=long_error),
        _node(ManagedPipelineRunStatus.SUCCEEDED),
    ]
    _output_assets, aggregate_counts = _aggregate_node_results(nodes)
    now = datetime.now(timezone.utc)

    _set_terminal_status(
        run,
        nodes,
        aggregate_counts,
        border_blockers=[],
        now=now,
    )

    assert run.status == ManagedPipelineRunStatus.FAILED.value
    assert run.completed_at == now
    assert run.terminal_error_summary == long_error


def test_aggregate_outputs_keep_node_local_output_indexes() -> None:
    node = ManagedPipelineRunNode(
        id=uuid.uuid4(),
        run_id=uuid.uuid4(),
        definition_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        node_key="build_snapshot",
        node_type="function_run",
        status=ManagedPipelineRunStatus.SUCCEEDED.value,
        output_assets=[
            {
                "asset_kind": AssetKind.DATATABLE.value,
                "asset_id": str(uuid.uuid4()),
                "role": "hidden_source",
                "hidden_from_operator_outputs": True,
            },
            {
                "asset_kind": AssetKind.DATATABLE.value,
                "asset_id": str(uuid.uuid4()),
                "role": "operator_snapshot",
            },
        ],
    )

    output_assets, _aggregate_counts = _aggregate_node_results([node])

    assert output_assets[0]["node_key"] == "build_snapshot"
    assert output_assets[0]["output_index"] == 0
    assert output_assets[1]["node_key"] == "build_snapshot"
    assert output_assets[1]["output_index"] == 1


def test_successful_run_emits_workflow_output_lineage_once(
    db_session: Session,
    project: Project,
) -> None:
    definition = ManagedPipelineDefinition(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"Audit automation {uuid.uuid4()}",
        status="draft",
        created_by=project.owner_id,
        updated_by=project.owner_id,
    )
    output_id = uuid.uuid4()
    function_id = uuid.uuid4()
    run = ManagedPipelineRun(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        definition_id=definition.id,
        project_id=project.id,
        run_key=f"run-{uuid.uuid4()}",
        definition_version=1,
        trigger_reason="manual",
        status=ManagedPipelineRunStatus.RUNNING.value,
        actor_id=project.owner_id,
    )
    node = ManagedPipelineRunNode(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        run_id=run.id,
        definition_id=definition.id,
        project_id=project.id,
        node_key="build_report",
        node_type="function_run",
        status=ManagedPipelineRunStatus.SUCCEEDED.value,
        output_assets=[
            {
                "asset_kind": AssetKind.DATATABLE.value,
                "asset_id": str(output_id),
                "role": "audit_report_rows",
                "function_id": str(function_id),
                "function_name": "Compile audit rows",
                "run_node_id": "run-node-compile",
            },
            {
                "asset_kind": "ontology_contract",
                "asset_id": str(uuid.uuid4()),
                "role": "diagnostic",
            },
        ],
    )
    # Lineage records fail closed: the ``produces`` edge is only emitted for an
    # output asset that actually exists and belongs to the run's project, so the
    # DataTable the operation node claims to have produced must be persisted.
    output_table = DataTable(
        id=output_id,
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Audit report rows",
        pg_table_name=f"data_audit_{uuid.uuid4().hex[:12]}",
        columns=[],
        row_count=0,
        source_filename="",
        status="active",
    )
    db_session.add(definition)
    db_session.add(run)
    db_session.add(node)
    db_session.add(output_table)
    db_session.commit()

    now = datetime.now(timezone.utc)
    finalize_run(db_session, run, {}, now=now)
    finalize_run(db_session, run, {}, now=now)
    db_session.commit()

    edges = list(
        db_session.exec(
            select(AssetEdge)
            .where(AssetEdge.upstream_kind == AssetKind.WORKFLOW_AUTOMATION.value)
            .where(AssetEdge.upstream_id == definition.id)
            .where(AssetEdge.downstream_kind == AssetKind.DATATABLE.value)
            .where(AssetEdge.downstream_id == output_id)
        ).all()
    )
    assert len(edges) == 1
    assert edges[0].edge_type == "produces"
    assert edges[0].created_by == project.owner_id
    assert edges[0].edge_metadata["source"] == "workflow_automation_run"
    assert edges[0].edge_metadata["managed_pipeline_run_id"] == str(run.id)
    assert edges[0].edge_metadata["managed_pipeline_run_node_id"] == str(node.id)
    assert edges[0].edge_metadata["node_key"] == "build_report"
    assert edges[0].edge_metadata["function_id"] == str(function_id)
    assert edges[0].edge_metadata["function_name"] == "Compile audit rows"
    assert edges[0].locator == {
        "surface": "output",
        "run_id": str(run.id),
        "run_node_id": str(node.id),
        "node_key": "build_report",
        "node_type": "function_run",
        "output_role": "audit_report_rows",
        "function_id": str(function_id),
    }
    envelope = edges[0].edge_metadata["provenance_envelope"]
    assert envelope["input_assets"][0]["locator"] == edges[0].locator


def test_incremental_then_finalization_lineage_dedups_to_one_edge(
    db_session: Session,
    project: Project,
) -> None:
    """function_runtime records the produces edge incrementally as each output
    is materialized, then finalization re-emits for every output as a backstop.
    Both must build an identical locator (record_edge dedups on it), so the
    backstop is a no-op rather than a second edge for the same asset.

    Exercises the real function_runtime descriptor builder so that a regression
    dropping a locator field (e.g. node_type) from the incremental path is
    caught here."""
    from types import SimpleNamespace

    from backend.modules.managed_pipelines.function_runtime import (
        _function_output_lineage_asset,
    )
    from backend.modules.managed_pipelines.runs.finalization import (
        record_workflow_output_lineage_edge,
    )

    definition = ManagedPipelineDefinition(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"Audit automation {uuid.uuid4()}",
        status="draft",
        created_by=project.owner_id,
        updated_by=project.owner_id,
    )
    output_id = uuid.uuid4()
    function_id = uuid.uuid4()
    run = ManagedPipelineRun(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        definition_id=definition.id,
        project_id=project.id,
        run_key=f"run-{uuid.uuid4()}",
        definition_version=1,
        trigger_reason="manual",
        status=ManagedPipelineRunStatus.RUNNING.value,
        actor_id=project.owner_id,
    )
    node = ManagedPipelineRunNode(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        run_id=run.id,
        definition_id=definition.id,
        project_id=project.id,
        node_key="build_report",
        node_type="function_run",
        status=ManagedPipelineRunStatus.SUCCEEDED.value,
        output_assets=[
            {
                "asset_kind": AssetKind.DATATABLE.value,
                "asset_id": str(output_id),
                "role": "function_output",
                "function_id": str(function_id),
                "function_name": "Compile audit rows",
            }
        ],
    )
    output_table = DataTable(
        id=output_id,
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Audit report rows",
        pg_table_name=f"data_audit_{uuid.uuid4().hex[:12]}",
        columns=[],
        row_count=0,
        source_filename="",
        status="active",
    )
    db_session.add(definition)
    db_session.add(run)
    db_session.add(node)
    db_session.add(output_table)
    db_session.commit()

    # Incremental path (function_runtime): record the produces edge for the
    # asset as it is materialized, building the descriptor exactly as the runtime
    # does so a dropped locator field would diverge from finalization here.
    function = SimpleNamespace(
        id=function_id,
        name="Compile audit rows",
        provenance_emitter={},
        ai_provenance={},
    )
    record_workflow_output_lineage_edge(
        db_session,
        run,
        _function_output_lineage_asset(node.output_assets[0], function, node),
    )
    db_session.commit()

    # Finalization backstop re-emits for every output asset of the run.
    finalize_run(db_session, run, {}, now=datetime.now(timezone.utc))
    db_session.commit()

    edges = list(
        db_session.exec(
            select(AssetEdge)
            .where(AssetEdge.upstream_kind == AssetKind.WORKFLOW_AUTOMATION.value)
            .where(AssetEdge.upstream_id == definition.id)
            .where(AssetEdge.downstream_kind == AssetKind.DATATABLE.value)
            .where(AssetEdge.downstream_id == output_id)
        ).all()
    )
    assert len(edges) == 1
    assert edges[0].edge_type == "produces"


def test_test_run_finalization_does_not_dispatch_or_emit_durable_lineage(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    definition = ManagedPipelineDefinition(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"Audit automation {uuid.uuid4()}",
        status="draft",
        created_by=project.owner_id,
        updated_by=project.owner_id,
    )
    output_id = uuid.uuid4()
    run = ManagedPipelineRun(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        definition_id=definition.id,
        project_id=project.id,
        run_key=f"run-{uuid.uuid4()}",
        definition_version=1,
        trigger_reason="manual",
        status=ManagedPipelineRunStatus.RUNNING.value,
        actor_id=project.owner_id,
        input_fingerprints={"test_run": True},
    )
    node = ManagedPipelineRunNode(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        run_id=run.id,
        definition_id=definition.id,
        project_id=project.id,
        node_key="draft_report",
        node_type="agent_run",
        status=ManagedPipelineRunStatus.SUCCEEDED.value,
        output_assets=[
            {
                "asset_kind": AssetKind.DATATABLE.value,
                "asset_id": str(output_id),
                "role": "draft_rows",
                "test_run": True,
                "materialized": False,
            }
        ],
    )

    def fail_border_call(*_args, **_kwargs):
        raise AssertionError("test runs must not dispatch ontology border work")

    monkeypatch.setattr(
        "backend.modules.managed_pipelines.ontology.border.pipeline_border_ontology_review",
        fail_border_call,
    )
    monkeypatch.setattr(
        "backend.modules.managed_pipelines.ontology.border.pipeline_border_ontology_dispatches",
        fail_border_call,
    )
    db_session.add(definition)
    db_session.add(run)
    db_session.add(node)
    db_session.commit()

    finalize_run(db_session, run, {}, now=datetime.now(timezone.utc))
    db_session.commit()

    edges = list(
        db_session.exec(
            select(AssetEdge)
            .where(AssetEdge.upstream_kind == AssetKind.WORKFLOW_AUTOMATION.value)
            .where(AssetEdge.upstream_id == definition.id)
        ).all()
    )
    assert run.status == ManagedPipelineRunStatus.SUCCEEDED.value
    assert edges == []
