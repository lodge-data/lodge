"""Pipeline step lineage: ``runs`` edges to steps, pipeline edges only for orphan outputs."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

import pytest
from sqlmodel import Session, select

from backend.models.assets.edges import AssetEdge
from backend.models.connectors.configs import ConnectorConfig
from backend.models.pipelines.definitions import ManagedPipelineDefinition, ManagedPipelineNode
from backend.models.pipelines.enums import ManagedPipelineRunStatus, ManagedPipelineTriggerType
from backend.models.pipelines.runs import ManagedPipelineRun, ManagedPipelineRunNode
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.transforms import Transform
from backend.modules.assets import AssetKind
from backend.modules.lineage.service.edges import record_edge
from backend.modules.managed_pipelines.graph.execution import ExecutionNode
from backend.modules.managed_pipelines.runs.finalization import (
    finalize_run,
    record_workflow_output_lineage_edge,
    stamp_run_node_locator_fields,
)
from backend.modules.ontology.lineage_maintenance import backfill_pipeline_step_lineage
from backend.tests.support.pipeline_actors import pipeline_actor_scope  # noqa: F401

pytestmark = pytest.mark.unit


class _Graph:
    """A pipeline with a connector sync, a transform and a function step."""

    def __init__(self, session: Session, project: Project, *, trigger_reason: str = "manual"):
        self.session = session
        self.project = project
        self.definition = ManagedPipelineDefinition(
            id=uuid.uuid4(),
            tenant_id=project.tenant_id,
            project_id=project.id,
            name=f"Season totals {uuid.uuid4()}",
            status="draft",
            created_by=project.owner_id,
            updated_by=project.owner_id,
        )
        self.connector = ConnectorConfig(
            project_id=project.id,
            tenant_id=project.tenant_id,
            connector_type="lodge_project_assets",
            display_name="Box scores",
            credentials_encrypted="{}",
            status="active",
            config_json={},
        )
        self.transform = Transform(
            tenant_id=project.tenant_id,
            project_id=project.id,
            display_name="Season totals",
            kind="sql",
            source_code="SELECT 1",
        )
        self.raw_table = self._table("Box scores raw")
        self.totals_table = self._table("Season totals")
        self.report_table = self._table("Function report")
        session.add_all(
            [
                self.definition,
                self.connector,
                self.transform,
                self.raw_table,
                self.totals_table,
                self.report_table,
            ]
        )
        session.commit()
        self.run = ManagedPipelineRun(
            id=uuid.uuid4(),
            tenant_id=project.tenant_id,
            definition_id=self.definition.id,
            project_id=project.id,
            run_key=f"run-{uuid.uuid4()}",
            definition_version=1,
            trigger_reason=trigger_reason,
            status=ManagedPipelineRunStatus.RUNNING.value,
            actor_id=project.owner_id,
        )
        self.configs: dict[str, tuple[str, dict[str, Any]]] = {
            "sync": ("connector_sync", {"connector_id": str(self.connector.id)}),
            "totals": ("transform_run", {"transform_id": str(self.transform.id)}),
            "report": ("function_run", {"function_id": str(uuid.uuid4())}),
        }
        outputs = {
            "sync": self.raw_table,
            "totals": self.totals_table,
            "report": self.report_table,
        }
        self.nodes = [
            ManagedPipelineRunNode(
                id=uuid.uuid4(),
                tenant_id=project.tenant_id,
                run_id=self.run.id,
                definition_id=self.definition.id,
                project_id=project.id,
                node_key=key,
                node_type=node_type,
                status=ManagedPipelineRunStatus.SUCCEEDED.value,
                output_assets=[
                    {"asset_kind": AssetKind.DATATABLE.value, "asset_id": str(outputs[key].id)}
                ],
            )
            for key, (node_type, _config) in self.configs.items()
        ]
        session.add(self.run)
        session.add_all(self.nodes)
        session.commit()

    def _table(self, name: str) -> DataTable:
        return DataTable(
            id=uuid.uuid4(),
            tenant_id=self.project.tenant_id,
            project_id=self.project.id,
            display_name=name,
            pg_table_name=f"data_{uuid.uuid4().hex[:12]}",
            columns=[],
            row_count=0,
            source_filename="",
            status="active",
        )

    def definition_nodes(self) -> dict[str, ExecutionNode]:
        return {
            key: ExecutionNode(
                node_key=key, node_type=node_type, config=config, dependencies=[], enabled=True
            )
            for key, (node_type, config) in self.configs.items()
        }

    def store_definition_nodes(self) -> None:
        """Persist the graph as stored nodes, which a run with no version snapshot reads."""
        self.session.add_all(
            ManagedPipelineNode(
                tenant_id=self.project.tenant_id,
                definition_id=self.definition.id,
                project_id=self.project.id,
                node_key=key,
                node_type=node_type,
                display_name=key,
                config=config,
                dependencies=[],
            )
            for key, (node_type, config) in self.configs.items()
        )
        self.session.commit()

    def record_step_outputs(self) -> None:
        """What the connector and transform runtimes record for their own outputs."""
        for kind, asset_id, table in (
            (AssetKind.CONNECTOR, self.connector.id, self.raw_table),
            (AssetKind.TRANSFORM, self.transform.id, self.totals_table),
        ):
            record_edge(
                self.session,
                upstream_kind=kind,
                upstream_id=asset_id,
                downstream_kind=AssetKind.DATATABLE,
                downstream_id=table.id,
                edge_type="produces",
                tenant_id=self.project.tenant_id,
            )
        self.session.commit()

    def pipeline_edges(self) -> list[AssetEdge]:
        return list(
            self.session.exec(
                select(AssetEdge)
                .where(AssetEdge.upstream_kind == AssetKind.WORKFLOW_AUTOMATION.value)
                .where(AssetEdge.upstream_id == self.definition.id)
                .order_by(AssetEdge.edge_type, AssetEdge.downstream_kind)
            ).all()
        )


def _edge_targets(edges: list[AssetEdge]) -> list[tuple[str, str, uuid.UUID]]:
    return sorted((edge.edge_type, edge.downstream_kind, edge.downstream_id) for edge in edges)


def test_finalization_records_runs_edges_and_drops_step_owned_output_edges(
    db_session: Session,
    project: Project,
) -> None:
    graph = _Graph(db_session, project)
    graph.record_step_outputs()

    now = datetime.now(timezone.utc)
    finalize_run(db_session, graph.run, graph.definition_nodes(), now=now)
    finalize_run(db_session, graph.run, graph.definition_nodes(), now=now)
    db_session.commit()

    edges = graph.pipeline_edges()
    assert _edge_targets(edges) == sorted(
        [
            ("produces", AssetKind.DATATABLE.value, graph.report_table.id),
            ("runs", AssetKind.CONNECTOR.value, graph.connector.id),
            ("runs", AssetKind.TRANSFORM.value, graph.transform.id),
        ]
    )
    runs_to_transform = next(edge for edge in edges if edge.downstream_id == graph.transform.id)
    totals_node = next(node for node in graph.nodes if node.node_key == "totals")
    assert runs_to_transform.locator == {
        "surface": "node",
        "run_id": str(graph.run.id),
        "run_node_id": str(totals_node.id),
        "node_key": "totals",
        "node_type": "transform_run",
    }
    assert runs_to_transform.edge_metadata["managed_pipeline_run_id"] == str(graph.run.id)


def test_finalization_keeps_pipeline_edge_when_step_lineage_is_missing(
    db_session: Session,
    project: Project,
) -> None:
    """A step that recorded no produces edge leaves the pipeline as the only producer."""
    graph = _Graph(db_session, project)

    finalize_run(db_session, graph.run, graph.definition_nodes(), now=datetime.now(timezone.utc))
    db_session.commit()

    assert _edge_targets(graph.pipeline_edges()) == sorted(
        [
            ("produces", AssetKind.DATATABLE.value, graph.raw_table.id),
            ("produces", AssetKind.DATATABLE.value, graph.totals_table.id),
            ("produces", AssetKind.DATATABLE.value, graph.report_table.id),
            ("runs", AssetKind.CONNECTOR.value, graph.connector.id),
            ("runs", AssetKind.TRANSFORM.value, graph.transform.id),
        ]
    )


def test_observed_connector_is_upstream_not_a_step(
    db_session: Session,
    project: Project,
) -> None:
    """A connector-completion run observes the sync that fired it: no runs edge,
    and the connector's own produces edge still owns the synced table."""
    graph = _Graph(
        db_session,
        project,
        trigger_reason=ManagedPipelineTriggerType.CONNECTOR_COMPLETION.value,
    )
    graph.run.input_fingerprints = {"completed_connector_id": str(graph.connector.id)}
    db_session.add(graph.run)
    db_session.commit()
    graph.record_step_outputs()

    finalize_run(db_session, graph.run, graph.definition_nodes(), now=datetime.now(timezone.utc))
    db_session.commit()

    assert _edge_targets(graph.pipeline_edges()) == sorted(
        [
            ("produces", AssetKind.DATATABLE.value, graph.report_table.id),
            ("runs", AssetKind.TRANSFORM.value, graph.transform.id),
        ]
    )


@pytest.mark.usefixtures("pipeline_actor_scope")
def test_backfill_derives_runs_edges_and_retires_redundant_pipeline_edges(
    db_session: Session,
    project: Project,
) -> None:
    graph = _Graph(db_session, project)
    graph.store_definition_nodes()
    graph.record_step_outputs()
    graph.run.status = ManagedPipelineRunStatus.SUCCEEDED.value
    db_session.add(graph.run)
    # The history earlier releases left: one pipeline produces edge per output.
    for node in graph.nodes:
        for asset in node.output_assets:
            record_workflow_output_lineage_edge(
                db_session, graph.run, stamp_run_node_locator_fields(asset, node)
            )
    db_session.commit()
    assert len(graph.pipeline_edges()) == 3

    preview = backfill_pipeline_step_lineage(db_session, project_id=project.id, dry_run=True)
    assert (preview.runs_scanned, preview.runs_edges_recorded) == (1, 2)
    assert preview.produces_edges_retired == 2
    assert len(graph.pipeline_edges()) == 3

    first = backfill_pipeline_step_lineage(db_session, project_id=project.id)
    second = backfill_pipeline_step_lineage(db_session, project_id=project.id)

    assert first.produces_edges_retired == 2
    assert second.produces_edges_retired == 0
    assert _edge_targets(graph.pipeline_edges()) == sorted(
        [
            ("produces", AssetKind.DATATABLE.value, graph.report_table.id),
            ("runs", AssetKind.CONNECTOR.value, graph.connector.id),
            ("runs", AssetKind.TRANSFORM.value, graph.transform.id),
        ]
    )

    # Live finalization of the same run lands on the backfilled edges.
    graph.run.status = ManagedPipelineRunStatus.RUNNING.value
    finalize_run(db_session, graph.run, graph.definition_nodes(), now=datetime.now(timezone.utc))
    db_session.commit()
    assert len(graph.pipeline_edges()) == 3


@pytest.mark.usefixtures("pipeline_actor_scope")
def test_backfill_skips_test_runs(db_session: Session, project: Project) -> None:
    graph = _Graph(db_session, project)
    graph.store_definition_nodes()
    graph.record_step_outputs()
    graph.run.status = ManagedPipelineRunStatus.SUCCEEDED.value
    graph.run.input_fingerprints = {"test_run": True}
    db_session.add(graph.run)
    db_session.commit()

    result = backfill_pipeline_step_lineage(db_session, project_id=project.id)

    assert result.runs_edges_recorded == 0
    assert graph.pipeline_edges() == []
