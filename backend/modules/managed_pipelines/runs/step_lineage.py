"""Pipeline step lineage: which assets a run executed, and which outputs they own.

A pipeline does not produce a step's output itself. When a transform node
runs, the transform records ``transform -> table`` (``produces``); when a
connector node syncs, the connector records ``connector -> table``. The
pipeline's part is that it executed that step, recorded here as one ``runs``
edge from the pipeline to the step asset. A direct ``pipeline -> output``
``produces`` edge is kept only for outputs no step asset accounts for (a
function's files, an agent's documents), because nothing else records them.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from sqlalchemy import tuple_
from sqlmodel import Session, col, select

from backend.models.assets.edges import AssetEdge, EmitterEnvelope
from backend.models.modeling.lifecycle import ModelVersion
from backend.models.pipelines.enums import ManagedPipelineNodeType, ManagedPipelineRunStatus
from backend.models.pipelines.runs import ManagedPipelineRun, ManagedPipelineRunNode
from backend.modules.assets import AssetKind, model_for
from backend.modules.lineage.service.edges import record_edge
from backend.modules.managed_pipelines.graph.execution import ExecutionNode
from backend.modules.managed_pipelines.nodes.base import base_definition_for_node_type
from backend.modules.managed_pipelines.runtime.connector_helpers import (
    CONNECTOR_DISPATCH_MODE_PIPELINE,
)
from backend.modules.managed_pipelines.typed_io.common import coerce_uuid

RUNS_EDGE_TYPE = "runs"
PRODUCES_EDGE_TYPE = "produces"

AssetRef = tuple[AssetKind, uuid.UUID]
# An output, keyed by the run node that produced it.
OutputKey = tuple[str | None, AssetRef]


@dataclass(frozen=True)
class NodeStep:
    """An asset one run node acted through.

    ``executed`` is False when the node only observed the asset: a connector
    node in ``observe`` mode waits for a sync the connector ran on its own
    schedule, so the connector is upstream of the pipeline, not inside it. An
    observed step still accounts for the outputs it produced.
    """

    ref: AssetRef
    executed: bool


RunSteps = list[tuple[ManagedPipelineRunNode, list[NodeStep]]]


def asset_kind_of(value: object) -> AssetKind | None:
    if not isinstance(value, str):
        return None
    try:
        return AssetKind(value)
    except ValueError:
        return None


def output_key(node_key: object, ref: AssetRef) -> OutputKey:
    return (node_key if isinstance(node_key, str) else None, ref)


def pipeline_emitter(run: ManagedPipelineRun, node_key: str) -> EmitterEnvelope:
    """The envelope for lineage the pipeline run itself records."""
    return EmitterEnvelope(
        user_id=run.actor_id,
        run_id=run.id,
        tool_name="managed_pipeline",
        extra=pipeline_emitter_extra(run, node_key),
    )


def pipeline_emitter_extra(run: ManagedPipelineRun, node_key: str) -> dict[str, str]:
    return {
        "managed_pipeline_definition_id": str(run.definition_id),
        "managed_pipeline_run_id": str(run.id),
        "managed_pipeline_node_key": node_key,
    }


def asset_in_run_project(
    session: Session,
    asset_kind: AssetKind,
    asset_id: uuid.UUID,
    run: ManagedPipelineRun,
) -> bool:
    """Fail-closed guard: lineage only names assets that exist in the run's project."""
    row = session.get(model_for(asset_kind), asset_id)
    if row is None:
        return False
    if getattr(row, "project_id", None) != run.project_id:
        return False
    if run.tenant_id is None:
        return True
    return getattr(row, "tenant_id", None) in (run.tenant_id, None)


def steps_for_run(
    session: Session,
    run: ManagedPipelineRun,
    run_nodes: Iterable[ManagedPipelineRunNode],
    definition_nodes: Mapping[str, ExecutionNode],
) -> RunSteps:
    """Each finished node with the step assets it acted through.

    Only succeeded nodes count: lineage records what the run completed, the
    same rule finalization applies to outputs.
    """
    return [
        (node, _node_steps(session, run, node, definition_nodes.get(node.node_key)))
        for node in run_nodes
        if node.status == ManagedPipelineRunStatus.SUCCEEDED.value
    ]


def _node_steps(
    session: Session,
    run: ManagedPipelineRun,
    run_node: ManagedPipelineRunNode,
    definition_node: ExecutionNode | None,
) -> list[NodeStep]:
    from backend.modules.managed_pipelines.runtime.connector import connector_dispatch_mode

    steps: list[NodeStep] = []
    config = definition_node.config if definition_node is not None else {}
    config_ref = _config_step_ref(session, run_node.node_type, config)
    if config_ref is not None:
        executed = True
        if config_ref[0] == AssetKind.CONNECTOR:
            mode = connector_dispatch_mode(run, config, config_ref[1])
            executed = mode == CONNECTOR_DISPATCH_MODE_PIPELINE
        steps.append(NodeStep(config_ref, executed))
    # A governed ontology operation the node executed is a step too: the
    # operation run records the entities it produced.
    for asset in run_node.output_assets or []:
        if not isinstance(asset, dict):
            continue
        if asset_kind_of(asset.get("asset_kind")) != AssetKind.ONTOLOGY_OPERATION:
            continue
        operation_id = coerce_uuid(asset.get("asset_id"))
        if operation_id is not None:
            steps.append(NodeStep((AssetKind.ONTOLOGY_OPERATION, operation_id), True))
    return steps


def _config_step_ref(
    session: Session,
    node_type: str,
    config: Mapping[str, Any],
) -> AssetRef | None:
    # model_predict names a model *version*; the step asset is its model.
    if node_type == ManagedPipelineNodeType.MODEL_PREDICT.value:
        version_id = coerce_uuid(config.get("model_version_id"))
        version = session.get(ModelVersion, version_id) if version_id is not None else None
        return (AssetKind.MODEL, version.model_id) if version is not None else None
    definition = base_definition_for_node_type(node_type)
    if definition is None or definition.step_asset is None:
        return None
    kind, config_key = definition.step_asset
    asset_id = coerce_uuid(config.get(config_key))
    return (AssetKind(kind), asset_id) if asset_id is not None else None


def record_runs_edges(
    session: Session,
    run: ManagedPipelineRun,
    steps: RunSteps,
    *,
    dry_run: bool = False,
) -> int:
    """Record ``pipeline -runs-> step`` for every executed step. Idempotent.

    Returns how many edges the run carries; ``dry_run`` counts without writing.
    """
    recorded = 0
    for node, node_steps in steps:
        for step in node_steps:
            kind, asset_id = step.ref
            if not step.executed or not asset_in_run_project(session, kind, asset_id, run):
                continue
            recorded += 1
            if dry_run:
                continue
            record_edge(
                session,
                upstream_kind=AssetKind.WORKFLOW_AUTOMATION,
                upstream_id=run.definition_id,
                downstream_kind=kind,
                downstream_id=asset_id,
                edge_type=RUNS_EDGE_TYPE,
                edge_metadata={
                    "source": "workflow_automation_run",
                    "managed_pipeline_run_id": str(run.id),
                    "managed_pipeline_run_node_id": str(node.id),
                    "node_key": node.node_key,
                    "trigger_reason": run.trigger_reason,
                },
                created_by=run.actor_id,
                tenant_id=run.tenant_id,
                locator={
                    "surface": "node",
                    "run_id": str(run.id),
                    "run_node_id": str(node.id),
                    "node_key": node.node_key,
                    "node_type": node.node_type,
                },
                emitter=pipeline_emitter(run, node.node_key),
            )
    return recorded


def step_accounted_outputs(
    session: Session,
    run: ManagedPipelineRun,
    steps: RunSteps,
    outputs: Iterable[OutputKey],
) -> set[OutputKey]:
    """Outputs that a step of their producing node accounts for.

    An output is accounted for when it is the step itself (an operation run the
    node executed) or when one of the node's steps already recorded a
    ``produces`` edge to it. The check reads recorded edges rather than
    assuming them, so an output whose step lineage is missing keeps its
    pipeline edge instead of losing its only producer.
    """
    pending = list(outputs)
    refs_by_node = {node.node_key: {step.ref for step in node_steps} for node, node_steps in steps}
    step_refs = set().union(*refs_by_node.values())
    output_refs = {ref for _, ref in pending}
    produced: dict[AssetRef, set[AssetRef]] = {}
    if step_refs and output_refs:
        rows = session.exec(
            select(
                AssetEdge.upstream_kind,
                AssetEdge.upstream_id,
                AssetEdge.downstream_kind,
                AssetEdge.downstream_id,
            )
            .where(AssetEdge.edge_type == PRODUCES_EDGE_TYPE)
            .where(_tenant_clause(run.tenant_id))
            .where(
                tuple_(col(AssetEdge.upstream_kind), col(AssetEdge.upstream_id)).in_(
                    [(kind.value, asset_id) for kind, asset_id in step_refs]
                )
            )
            .where(
                tuple_(col(AssetEdge.downstream_kind), col(AssetEdge.downstream_id)).in_(
                    [(kind.value, asset_id) for kind, asset_id in output_refs]
                )
            )
            .distinct()
        ).all()
        for upstream_kind, upstream_id, downstream_kind, downstream_id in rows:
            produced.setdefault((AssetKind(downstream_kind), downstream_id), set()).add(
                (AssetKind(upstream_kind), upstream_id)
            )
    return {
        (node_key, ref)
        for node_key, ref in pending
        if refs_by_node.get(node_key or "", set()) & (produced.get(ref, set()) | {ref})
    }


def _tenant_clause(tenant_id: uuid.UUID | None) -> Any:
    if tenant_id is None:
        return col(AssetEdge.tenant_id).is_(None)
    return col(AssetEdge.tenant_id) == tenant_id


__all__ = [
    "PRODUCES_EDGE_TYPE",
    "AssetRef",
    "NodeStep",
    "OutputKey",
    "RunSteps",
    "asset_in_run_project",
    "asset_kind_of",
    "output_key",
    "pipeline_emitter",
    "pipeline_emitter_extra",
    "record_runs_edges",
    "step_accounted_outputs",
    "steps_for_run",
]
