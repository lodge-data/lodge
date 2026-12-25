"""Definition snapshot lookup helpers for managed-pipeline execution."""

from __future__ import annotations

from typing import Any

from sqlmodel import Session, select

import backend.modules.managed_pipelines.graph.execution as _execution_graph
from backend.models.pipelines import (
    ManagedPipelineDefinition,
    ManagedPipelineDefinitionVersion,
    ManagedPipelineRun,
)
from backend.modules.managed_pipelines.definitions.state import definition_to_parts


def definition_nodes_by_key(
    session: Session,
    definition: ManagedPipelineDefinition,
    definition_version: int,
) -> dict[str, _execution_graph.ExecutionNode]:
    version = session.exec(
        select(ManagedPipelineDefinitionVersion)
        .where(ManagedPipelineDefinitionVersion.definition_id == definition.id)
        .where(ManagedPipelineDefinitionVersion.version == definition_version)
    ).first()
    if version is not None:
        stored_nodes, _triggers = definition_to_parts(session, definition)
        stored_nodes_by_key = {node.node_key: node for node in stored_nodes}
        nodes = [
            _execution_graph.node_from_snapshot(
                _snapshot_with_stored_identity(raw_node, stored_nodes_by_key)
            )
            for raw_node in (version.snapshot or {}).get("nodes", [])
            if isinstance(raw_node, dict)
        ]
    else:
        stored_nodes, _triggers = definition_to_parts(session, definition)
        nodes = [_execution_graph.node_from_row(node) for node in stored_nodes]
    return {node.node_key: node for node in nodes}


def _snapshot_with_stored_identity(
    raw_node: dict[str, Any],
    stored_nodes_by_key: dict[str, Any],
) -> dict[str, Any]:
    if raw_node.get("node_id") and raw_node.get("definition_id"):
        return raw_node
    stored = stored_nodes_by_key.get(str(raw_node.get("node_key") or ""))
    if stored is None:
        return raw_node
    return {
        **raw_node,
        "node_id": raw_node.get("node_id") or str(stored.id),
        "definition_id": raw_node.get("definition_id") or str(stored.definition_id),
    }


def retry_policy_for_version(
    session: Session,
    definition: ManagedPipelineDefinition,
    definition_version: int,
) -> dict[str, Any]:
    version = session.exec(
        select(ManagedPipelineDefinitionVersion)
        .where(ManagedPipelineDefinitionVersion.definition_id == definition.id)
        .where(ManagedPipelineDefinitionVersion.version == definition_version)
    ).first()
    if version is None:
        return definition.retry_policy or {}
    snapshot = version.snapshot or {}
    policy = snapshot.get("retry_policy")
    return policy if isinstance(policy, dict) else {}


def definition_nodes_for_run(
    session: Session,
    run: ManagedPipelineRun,
) -> dict[str, _execution_graph.ExecutionNode]:
    definition = session.get(ManagedPipelineDefinition, run.definition_id)
    if definition is None:
        return {}
    return definition_nodes_by_key(session, definition, run.definition_version)
