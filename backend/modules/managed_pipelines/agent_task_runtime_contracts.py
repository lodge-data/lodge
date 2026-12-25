"""Typed row contracts agent-task nodes hand off to downstream action nodes."""

from __future__ import annotations

from typing import Any

from sqlmodel import Session

from backend.models.knowledge.ontology_operations import OntologyOperationTypeDefinition
from backend.models.pipelines.runs import ManagedPipelineRunNode
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines.graph import execution as _execution_graph
from backend.modules.managed_pipelines.service import ManagedPipelineValidationError
from backend.modules.managed_pipelines.typed_io import UPSTREAM_KEY
from backend.modules.managed_pipelines.validation.refs import coerce_uuid


def downstream_action_row_contracts(
    session: Session,
    *,
    project: Project,
    agent_node: _execution_graph.ExecutionNode,
    run_node: ManagedPipelineRunNode,
) -> list[dict[str, Any]]:
    """Typed row contracts for governed consumers of this agent's rows.

    Returns nothing. It used to describe the row shape an ``operation_propose``
    node would read from an agent sitting between a query and a governed
    action -- but no pipeline node proposes governed operations any more, so
    there is no downstream consumer to describe a contract for. Governed
    action is an operational rule's job now, and a rule reads the object
    rather than a row bundle.

    Kept as the seam rather than deleted because the caller already threads
    it through the agent's prompt and its tool policy; removing the call
    sites is a separate change from removing the pipeline nodes.
    """
    return []


def _agent_hops_to_consumer(
    nodes_by_key: dict[str, _execution_graph.ExecutionNode],
    *,
    producer_key: str,
    consumer_key: str,
) -> int | None:
    """Count intervening agent nodes on a pure agent-to-action path."""

    frontier: list[tuple[str, int]] = [(producer_key, 0)]
    visited = {producer_key}
    while frontier:
        current, hops = frontier.pop(0)
        for child in nodes_by_key.values():
            if current not in node_input_keys(child):
                continue
            if child.node_key == consumer_key:
                return hops
            if child.node_type != "agent_run" or child.node_key in visited:
                continue
            visited.add(child.node_key)
            frontier.append((child.node_key, hops + 1))
    return None


def _direct_agent_source_roles(
    nodes_by_key: dict[str, _execution_graph.ExecutionNode],
    *,
    agent_node: _execution_graph.ExecutionNode,
    fallback_role: str,
) -> list[str]:
    roles: list[str] = []
    for key in sorted(node_input_keys(agent_node)):
        upstream = nodes_by_key.get(key)
        if upstream is None or upstream.node_type != "agent_run":
            continue
        role = str(upstream.config.get("row_output_role") or "").strip() or fallback_role
        if role not in roles:
            roles.append(role)
    return roles


def node_input_keys(node: _execution_graph.ExecutionNode) -> set[str]:
    """The upstream node keys this node reads from.

    The one definition of the edge rule: an explicit ``$upstream`` binding
    wins, otherwise the declared dependencies. ``upstream_rows`` walks it
    forwards to hydrate; ``node_fixtures`` inverts it to find a mocked
    node's consumers. Both must agree, so neither restates it.
    """

    upstream = str(node.config.get(UPSTREAM_KEY) or "").strip()
    if upstream:
        return {upstream}
    return {
        dep_key
        for dep in node.dependencies or []
        if (dep_key := str(dep.get("node_key") or "").strip())
    }


def _contract_operation_type(
    session: Session,
    *,
    project: Project,
    raw_operation_type_id: Any,
) -> OntologyOperationTypeDefinition | None:
    try:
        operation_type_id = coerce_uuid(raw_operation_type_id, "operation_type_id")
    except ManagedPipelineValidationError:
        return None
    operation_type = session.get(OntologyOperationTypeDefinition, operation_type_id)
    if (
        operation_type is None
        or operation_type.project_id != project.id
        or operation_type.tenant_id != project.tenant_id
    ):
        return None
    return operation_type


__all__ = ["downstream_action_row_contracts"]
