"""Graph builder for managed pipeline definitions."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal

from sqlmodel import Session

from backend.models.pipelines import ManagedPipelineDefinition
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.managed_pipelines.graph.common import (
    _coerce_upstream_key,
    _coerce_upstream_keys,
    _declared_payload,
    _definition_scope,
    _node_asset_refs,
    _pipeline_edges,
)
from backend.modules.managed_pipelines.graph.lineage import (
    _direct_lineage_edges,
    _edge_endpoint_refs,
    _latest_materializations,
    _latest_run_nodes,
    _lineage_refs,
    _materialization_rows,
    _stale_lineage_warnings,
)
from backend.modules.managed_pipelines.graph.outputs import (
    _ontology_contract_rows,
    _output_datatable_rows,
    _pipeline_output_asset_ids,
    _pipeline_output_datatable_ids,
)
from backend.modules.managed_pipelines.graph.sensors import _sensor_rows_for_pipeline
from backend.modules.managed_pipelines.graph.types import PipelineGraph
from backend.modules.managed_pipelines.service import definition_to_parts
from backend.modules.managed_pipelines.typed_io import declared_inputs, declared_output


def build_pipeline_graph(
    session: Session,
    *,
    project: Project,
    definition: ManagedPipelineDefinition,
    view: Literal["full", "canvas"] = "full",
) -> PipelineGraph:
    _definition_scope(definition, project)
    nodes, triggers = definition_to_parts(session, definition)
    latest_nodes = _latest_run_nodes(session, definition, project)
    include_details = view == "full"
    refs = _lineage_refs(nodes) if include_details else set()
    if include_details and definition.workspace_kind == AssetKind.WORKFLOW_AUTOMATION.value:
        refs.add((AssetKind.WORKFLOW_AUTOMATION, definition.id))
    lineage_edges = (
        _direct_lineage_edges(session, refs, project.tenant_id) if include_details else []
    )
    lineage_refs = refs | _edge_endpoint_refs(lineage_edges)
    materializations = _latest_materializations(session, lineage_refs, project.tenant_id)
    warnings = _stale_lineage_warnings(
        node_refs=refs,
        lineage_edges=lineage_edges,
        materializations=materializations,
    )
    # Compute the pipeline's known output datatables once and share
    # the result across the sensor-bindings fetchers and the editor's
    # ``output_datatables`` block. Both paths previously called
    # ``_pipeline_output_datatable_ids`` independently.
    output_dt_ids = (
        _pipeline_output_datatable_ids(session, definition.id) if include_details else set()
    )
    output_document_ids = (
        _pipeline_output_asset_ids(session, definition.id, asset_kind=AssetKind.DOCUMENT)
        if include_details
        else set()
    )

    graph_nodes = [
        {
            "node_key": node.node_key,
            "node_type": node.node_type,
            "display_name": node.display_name,
            "enabled": node.enabled,
            "config": node.config or {},
            "asset_refs": _node_asset_refs(node),
            "last_run": latest_nodes.get(node.node_key),
            "declared_output": _declared_payload(declared_output(session, node, project)),
            "declared_inputs": [
                payload
                for payload in (
                    _declared_payload(item) for item in declared_inputs(session, node, project)
                )
                if payload is not None
            ],
            "upstream_node_key": _coerce_upstream_key(node.config),
            "upstream_node_keys": _coerce_upstream_keys(node.config),
        }
        for node in nodes
    ]
    return PipelineGraph(
        generated_at=datetime.now(timezone.utc),
        definition_id=definition.id,
        definition_name=definition.name,
        definition_triggers_enabled=definition.triggers_enabled,
        definition_version=definition.active_version,
        nodes=graph_nodes,
        edges=_pipeline_edges(nodes),
        triggers=[
            {
                "trigger_key": trigger.trigger_key,
                "trigger_type": trigger.trigger_type,
                "display_name": trigger.display_name,
                "enabled": trigger.enabled,
                "config": trigger.config or {},
                "last_fire_at": trigger.last_fire_at,
                "next_fire_at": trigger.next_fire_at,
            }
            for trigger in triggers
        ],
        asset_lineage_edges=[
            {
                "id": str(edge.id),
                "upstream_kind": edge.upstream_kind,
                "upstream_id": str(edge.upstream_id),
                "downstream_kind": edge.downstream_kind,
                "downstream_id": str(edge.downstream_id),
                "edge_type": edge.edge_type,
                "edge_metadata": edge.edge_metadata,
            }
            for edge in lineage_edges
        ],
        materializations=_materialization_rows(refs, materializations),
        sensors=_sensor_rows_for_pipeline(
            session,
            project=project,
            nodes=nodes,
            output_dt_ids=output_dt_ids,
        )
        if include_details
        else [],
        warnings=warnings,
        output_datatables=_output_datatable_rows(session, ids=output_dt_ids, project=project),
        ontology_contracts=_ontology_contract_rows(
            session,
            project=project,
            datatable_ids=output_dt_ids,
            document_ids=output_document_ids,
        ),
    )


__all__ = ["build_pipeline_graph"]
