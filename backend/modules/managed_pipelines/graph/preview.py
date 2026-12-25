"""Dry-run preview helpers for managed pipeline runs."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional

from sqlmodel import Session

from backend.models.pipelines import (
    ManagedPipelineDefinition,
    ManagedPipelineNode,
    ManagedPipelineNodeType,
    ManagedPipelineTrigger,
    ManagedPipelineTriggerType,
)
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines.graph.common import (
    _coerce_uuid,
    _definition_scope,
    _node_asset_refs,
    _pipeline_edges,
)
from backend.modules.managed_pipelines.graph.types import PipelineRunPreview
from backend.modules.managed_pipelines.service import (
    ManagedPipelineNotFoundError,
    ManagedPipelineValidationError,
    definition_to_parts,
)

_ASYNC_NODE_TYPES = {ManagedPipelineNodeType.CONNECTOR_SYNC.value}
_EXECUTABLE_NOW_TYPES = {
    ManagedPipelineNodeType.CONNECTOR_SYNC.value,
    ManagedPipelineNodeType.AGENT_RUN.value,
    ManagedPipelineNodeType.EXTERNAL_WEBHOOK.value,
    ManagedPipelineNodeType.CONNECTOR_WRITE.value,
    ManagedPipelineNodeType.NOTIFICATION.value,
    ManagedPipelineNodeType.FUNCTION_RUN.value,
    ManagedPipelineNodeType.ONTOLOGY_QUERY.value,
    ManagedPipelineNodeType.STREAM_ANALYTICS.value,
    ManagedPipelineNodeType.GEOCODE.value,
    ManagedPipelineNodeType.WEB_ENRICH.value,
    ManagedPipelineNodeType.TRANSFORM_RUN.value,
}


def _topological_nodes(nodes: list[ManagedPipelineNode]) -> list[ManagedPipelineNode]:
    by_key = {node.node_key: node for node in nodes}
    visiting: set[str] = set()
    visited: set[str] = set()
    ordered: list[ManagedPipelineNode] = []

    def visit(key: str) -> None:
        if key in visited:
            return
        if key in visiting:
            raise ManagedPipelineValidationError("pipeline graph contains a dependency cycle")
        visiting.add(key)
        node = by_key[key]
        for dep in node.dependencies or []:
            dep_key = str(dep.get("node_key") or "")
            if dep_key in by_key:
                visit(dep_key)
        visiting.remove(key)
        visited.add(key)
        ordered.append(node)

    for key in sorted(by_key):
        visit(key)
    return ordered


def _trigger_by_key(
    triggers: list[ManagedPipelineTrigger],
    trigger_key: Optional[str],
) -> Optional[ManagedPipelineTrigger]:
    if trigger_key is None:
        return next(
            (
                trigger
                for trigger in triggers
                if trigger.trigger_type == ManagedPipelineTriggerType.MANUAL.value
                and trigger.enabled
            ),
            None,
        )
    for trigger in triggers:
        if trigger.trigger_key == trigger_key and trigger.enabled:
            return trigger
    raise ManagedPipelineNotFoundError("pipeline trigger not found")


def _trigger_satisfied_node_keys(
    nodes: list[ManagedPipelineNode],
    trigger: Optional[ManagedPipelineTrigger],
) -> set[str]:
    if trigger is None:
        return set()
    config = trigger.config or {}
    satisfied: set[str] = set()
    if trigger.trigger_type == ManagedPipelineTriggerType.CONNECTOR_COMPLETION.value:
        connector_id = _coerce_uuid(config.get("connector_id"))
        if connector_id is None:
            return satisfied
        for node in nodes:
            if node.node_type != ManagedPipelineNodeType.CONNECTOR_SYNC.value:
                continue
            if _coerce_uuid((node.config or {}).get("connector_id")) == connector_id:
                satisfied.add(node.node_key)
    elif trigger.trigger_type == ManagedPipelineTriggerType.UPSTREAM_MATERIALIZATION.value:
        asset_kind = str(config.get("asset_kind") or "")
        asset_id = _coerce_uuid(config.get("asset_id"))
        if asset_id is None:
            return satisfied
        for node in nodes:
            for ref in _node_asset_refs(node):
                if ref["asset_kind"] == asset_kind and ref["asset_id"] == str(asset_id):
                    satisfied.add(node.node_key)
    return satisfied


def preview_pipeline_run(
    session: Session,
    *,
    project: Project,
    definition: ManagedPipelineDefinition,
    trigger_key: Optional[str] = None,
) -> PipelineRunPreview:
    _definition_scope(definition, project)
    nodes, triggers = definition_to_parts(session, definition)
    trigger = _trigger_by_key(triggers, trigger_key)
    satisfied_by_trigger = _trigger_satisfied_node_keys(nodes, trigger)
    ordered = _topological_nodes(nodes)
    node_statuses: dict[str, str] = {}
    preview_nodes: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []

    for node in ordered:
        dep_statuses: list[dict[str, Any]] = []
        blocked_by: list[str] = []
        deferred_by: list[str] = []
        for dep in node.dependencies or []:
            dep_key = str(dep.get("node_key") or "")
            upstream_status = node_statuses.get(dep_key)
            required = bool(dep.get("required", True))
            on_failure = str(dep.get("on_failure") or "stop_downstream")
            dep_statuses.append(
                {
                    "node_key": dep_key,
                    "status": upstream_status or "missing",
                    "required": required,
                    "on_failure": on_failure,
                }
            )
            if upstream_status is None:
                blocked_by.append(dep_key)
            elif (
                upstream_status in {"blocked", "skipped"} and required and on_failure != "continue"
            ):
                blocked_by.append(dep_key)
            elif upstream_status in {
                "will_dispatch_async",
                "will_run",
                "will_run_after_dependencies",
            }:
                deferred_by.append(dep_key)

        if not node.enabled:
            status = "skipped"
            reason = "node disabled"
        elif node.node_key in satisfied_by_trigger:
            status = "satisfied_by_trigger"
            reason = "trigger event already completed this upstream"
        elif blocked_by:
            status = "blocked"
            reason = f"waiting on {', '.join(blocked_by)}"
        elif node.node_type in _ASYNC_NODE_TYPES:
            status = "will_dispatch_async"
            reason = "async connector job will be queued"
        elif node.node_type in _EXECUTABLE_NOW_TYPES:
            if deferred_by:
                status = "will_run_after_dependencies"
                reason = f"will run after {', '.join(deferred_by)}"
            else:
                status = "will_run"
                reason = "all required upstream dependencies are ready"
        else:
            status = "blocked"
            reason = f"node type {node.node_type!r} is not executable by the runtime"
            warnings.append(
                {
                    "code": "runtime_not_wired",
                    "node_key": node.node_key,
                    "message": reason,
                }
            )

        node_statuses[node.node_key] = status
        preview_nodes.append(
            {
                "node_key": node.node_key,
                "node_type": node.node_type,
                "display_name": node.display_name,
                "status": status,
                "reason": reason,
                "dependencies": dep_statuses,
                "asset_refs": _node_asset_refs(node),
            }
        )

    trigger_payload = None
    if trigger is not None:
        trigger_payload = {
            "trigger_key": trigger.trigger_key,
            "trigger_type": trigger.trigger_type,
            "display_name": trigger.display_name,
            "config": trigger.config or {},
            "enabled": trigger.enabled,
        }
    return PipelineRunPreview(
        generated_at=datetime.now(timezone.utc),
        definition_id=definition.id,
        definition_name=definition.name,
        definition_triggers_enabled=definition.triggers_enabled,
        definition_version=definition.active_version,
        trigger=trigger_payload,
        nodes=preview_nodes,
        edges=_pipeline_edges(nodes),
        warnings=warnings,
    )


__all__ = ["preview_pipeline_run"]
