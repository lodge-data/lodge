"""Pure graph contract helpers for managed-pipeline execution."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any, Optional

from backend.models.pipelines import (
    ManagedPipelineNode,
    ManagedPipelineRunNode,
    ManagedPipelineRunStatus,
)
from backend.modules.managed_pipelines.runs.state import (
    OPEN_RUN_NODE_STATUSES,
    OUTSIDE_PARTIAL_SCOPE,
)
from backend.modules.managed_pipelines.service import (
    ManagedPipelineValidationError,
    graph_fingerprint,
)


@dataclass(frozen=True)
class ExecutionNode:
    node_key: str
    node_type: str
    config: dict[str, Any]
    dependencies: list[dict[str, Any]]
    enabled: bool
    node_id: str | None = None
    definition_id: str | None = None


def node_from_row(row: ManagedPipelineNode) -> ExecutionNode:
    return ExecutionNode(
        node_key=row.node_key,
        node_type=row.node_type,
        config=dict(row.config or {}),
        dependencies=list(row.dependencies or []),
        enabled=row.enabled,
        node_id=str(row.id),
        definition_id=str(row.definition_id),
    )


def node_from_snapshot(raw: dict[str, Any]) -> ExecutionNode:
    return ExecutionNode(
        node_key=str(raw["node_key"]),
        node_type=str(raw["node_type"]),
        config=dict(raw.get("config") or {}),
        dependencies=list(raw.get("dependencies") or []),
        enabled=bool(raw.get("enabled", True)),
        node_id=str(raw["node_id"]) if raw.get("node_id") else None,
        definition_id=str(raw["definition_id"]) if raw.get("definition_id") else None,
    )


def topological_nodes(nodes: dict[str, ExecutionNode]) -> list[ExecutionNode]:
    visiting: set[str] = set()
    visited: set[str] = set()
    ordered: list[ExecutionNode] = []

    def visit(node_key: str) -> None:
        if node_key in visited:
            return
        if node_key in visiting:
            raise ManagedPipelineValidationError("pipeline graph contains a dependency cycle")
        visiting.add(node_key)
        node = nodes[node_key]
        for dep in node.dependencies or []:
            dep_key = str(dep.get("node_key") or "")
            if dep_key in nodes:
                visit(dep_key)
        visiting.remove(node_key)
        visited.add(node_key)
        ordered.append(node)

    for key in sorted(nodes):
        visit(key)
    return ordered


def downstream_node_keys(node_key: str, nodes: Iterable[ExecutionNode]) -> set[str]:
    """Every node transitively dependent on ``node_key`` via ``dependencies``.

    Uses the same dependency edges the topological sort + readiness checks use,
    so "downstream" here means exactly the nodes that wait for ``node_key`` to
    finish before they can run.
    """
    dependents: dict[str, set[str]] = {}
    for node in nodes:
        for dep in node.dependencies or []:
            dep_key = str(dep.get("node_key") or "")
            if dep_key:
                dependents.setdefault(dep_key, set()).add(node.node_key)
    reachable: set[str] = set()
    frontier = [node_key]
    while frontier:
        current = frontier.pop()
        for child in dependents.get(current, set()):
            if child not in reachable:
                reachable.add(child)
                frontier.append(child)
    return reachable


def has_downstream_pending_in_scope(
    node_key: str,
    nodes: Iterable[ExecutionNode],
    run_nodes: dict[str, ManagedPipelineRunNode],
) -> bool:
    """True when a transitive dependent of ``node_key`` is in this run's scope
    and not yet terminal.

    Out-of-scope nodes are created ``skipped`` (terminal), so this is exactly
    the pause trigger: a FULL run (or a run-to/from a node that pulls downstream
    into scope) has downstream ``pending`` nodes here, while an individual
    execute-node run has only the gate in scope and every dependent skipped.
    """
    node_list = list(nodes)
    for dep_key in downstream_node_keys(node_key, node_list):
        downstream = run_nodes.get(dep_key)
        if downstream is not None and downstream.status in OPEN_RUN_NODE_STATUSES:
            return True
    return False


def node_input_fingerprint(node: ExecutionNode, extra: Optional[dict[str, Any]] = None) -> str:
    payload: dict[str, Any] = {
        "node_key": node.node_key,
        "node_type": node.node_type,
        "config": node.config,
        "dependencies": node.dependencies,
        "enabled": node.enabled,
    }
    if extra:
        payload["extra"] = extra
    return graph_fingerprint(payload)


def dependency_blocked_reason(
    node: ExecutionNode,
    run_nodes: dict[str, ManagedPipelineRunNode],
    *,
    ignore_outside_partial_scope: bool = False,
) -> Optional[str]:
    for dep in node.dependencies or []:
        dep_key = str(dep.get("node_key") or "")
        upstream = run_nodes.get(dep_key)
        if upstream is None:
            return f"dependency {dep_key!r} has no run record"
        if upstream.status in OPEN_RUN_NODE_STATUSES:
            return None
        if upstream.status == ManagedPipelineRunStatus.SUCCEEDED.value:
            continue
        if ignore_outside_partial_scope and _is_outside_partial_scope(upstream):
            continue

        required = bool(dep.get("required", True))
        on_failure = str(dep.get("on_failure") or "stop_downstream")
        if required and on_failure == "stop_downstream":
            return f"required dependency {dep_key!r} ended as {upstream.status}"
    return None


def dependencies_ready(
    node: ExecutionNode,
    run_nodes: dict[str, ManagedPipelineRunNode],
    *,
    ignore_outside_partial_scope: bool = False,
) -> bool:
    for dep in node.dependencies or []:
        dep_key = str(dep.get("node_key") or "")
        upstream = run_nodes.get(dep_key)
        if upstream is None or upstream.status in OPEN_RUN_NODE_STATUSES:
            return False
        if ignore_outside_partial_scope and _is_outside_partial_scope(upstream):
            continue
        required = bool(dep.get("required", True))
        on_failure = str(dep.get("on_failure") or "stop_downstream")
        if (
            upstream.status != ManagedPipelineRunStatus.SUCCEEDED.value
            and required
            and on_failure == "stop_downstream"
        ):
            return False
    return True


def _is_outside_partial_scope(run_node: ManagedPipelineRunNode) -> bool:
    return (
        run_node.status == ManagedPipelineRunStatus.SKIPPED.value
        and run_node.skipped_reason == OUTSIDE_PARTIAL_SCOPE
    )
