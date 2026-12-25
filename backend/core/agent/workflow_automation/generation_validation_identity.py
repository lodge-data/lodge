"""Node-key identity and dependency-graph validation for generated payloads."""

from __future__ import annotations

from itertools import combinations
from typing import Any

from backend.core.agent.workflow_automation.generation_validation_helpers import (
    _dependency_target,
    _raise_duplicate,
)
from backend.models.pipelines.enums import ManagedPipelineNodeType


def validate_generation_identity(
    payload: dict[str, Any],
    functions_payload: list[Any],
    *,
    existing_node_keys: set[str] | None = None,
) -> None:
    from backend.core.agent.workflow_automation.graph_builder import (
        agent_node_key,
        function_node_key,
    )

    connector_node_keys = _raw_node_keys(payload.get("connector_nodes") or [], "connector_nodes")
    analytics_node_keys = _raw_node_keys(payload.get("analytics_nodes") or [], "analytics_nodes")
    ontology_node_keys = _raw_node_keys(payload.get("ontology_nodes") or [], "ontology_nodes")
    writeback_node_keys = _raw_node_keys(payload.get("writeback_nodes") or [], "writeback_nodes")
    raw_agent_nodes = payload.get("agent_nodes") or []
    agent_node_keys: list[str] = []
    agent_aliases: set[str] = set()
    for index, raw in enumerate(raw_agent_nodes):
        if not isinstance(raw, dict):
            raise ValueError(f"agent_nodes[{index}] must be an object")
        identifier = str(raw.get("key") or raw.get("node_key") or raw.get("name") or "").strip()
        if not identifier:
            raise ValueError(f"agent_nodes[{index}].key or name is required")
        node_key = str(raw.get("node_key") or agent_node_key(identifier)).strip()
        agent_node_keys.append(node_key)
        agent_aliases.add(identifier)
        agent_aliases.add(node_key)
    _raise_duplicate(agent_node_keys, "agent_nodes node_key")
    function_identifiers: list[str] = []
    function_node_keys: list[str] = []
    function_aliases: set[str] = set()
    for index, raw in enumerate(functions_payload):
        if not isinstance(raw, dict):
            raise ValueError(f"functions[{index}] must be an object")
        identifier = str(raw.get("key") or raw.get("name") or "").strip()
        if not identifier:
            raise ValueError(f"functions[{index}].key or functions[{index}].name is required")
        node_key = function_node_key(identifier)
        function_identifiers.append(identifier)
        function_node_keys.append(node_key)
        function_aliases.add(identifier)
        function_aliases.add(node_key)
    _raise_duplicate(function_identifiers, "functions key/name")
    _raise_duplicate(function_node_keys, "function node_key")

    connector_key_set = set(connector_node_keys)
    analytics_key_set = set(analytics_node_keys)
    ontology_key_set = set(ontology_node_keys)
    writeback_key_set = set(writeback_node_keys)
    agent_key_set = set(agent_node_keys)
    boundary_key_sets = [
        connector_key_set,
        analytics_key_set,
        ontology_key_set,
        writeback_key_set,
        agent_key_set,
    ]
    boundary_duplicates: set[str] = set()
    for left, right in combinations(boundary_key_sets, 2):
        boundary_duplicates |= left & right
    if boundary_duplicates:
        key = sorted(boundary_duplicates)[0]
        raise ValueError(f"multiple generated node groups define node_key {key!r}")

    reserved_boundary_keys = (
        connector_key_set
        | analytics_key_set
        | ontology_key_set
        | writeback_key_set
        | agent_key_set
    )
    function_collisions = set(function_node_keys) & reserved_boundary_keys
    if function_collisions:
        key = sorted(function_collisions)[0]
        raise ValueError(f"generated function node_key {key!r} collides with a boundary node")

    alias_collisions = (
        (function_aliases & connector_key_set)
        | (function_aliases & analytics_key_set)
        | (function_aliases & ontology_key_set)
        | (function_aliases & agent_key_set)
    )
    if alias_collisions:
        key = sorted(alias_collisions)[0]
        raise ValueError(
            f"function dependency alias {key!r} collides with another node_key"
        )
    agent_alias_collisions = agent_aliases & (
        connector_key_set | analytics_key_set | ontology_key_set
    )
    if agent_alias_collisions:
        key = sorted(agent_alias_collisions)[0]
        raise ValueError(f"agent dependency alias {key!r} collides with another node_key")

    function_aliases_by_key = {
        **{
            identifier: node_key
            for identifier, node_key in zip(
                function_identifiers,
                function_node_keys,
                strict=False,
            )
        },
        **{node_key: node_key for node_key in function_node_keys},
    }
    existing_aliases_by_key = {
        node_key: node_key for node_key in (existing_node_keys or set())
    }
    connector_aliases_by_key = {node_key: node_key for node_key in connector_node_keys}
    writeback_aliases_by_key = {node_key: node_key for node_key in writeback_node_keys}
    analytics_aliases_by_key = {node_key: node_key for node_key in analytics_node_keys}
    ontology_aliases_by_key = {node_key: node_key for node_key in ontology_node_keys}
    agent_aliases_by_key = {
        **{
            str(raw.get("key") or raw.get("node_key") or raw.get("name")): node_key
            for raw, node_key in zip(raw_agent_nodes, agent_node_keys, strict=False)
            if isinstance(raw, dict)
        },
        **{node_key: node_key for node_key in agent_node_keys},
    }
    _validate_boundary_dependencies(
        payload.get("connector_nodes") or [],
        "connector_nodes",
        aliases={**existing_aliases_by_key, **connector_aliases_by_key},
    )
    _validate_boundary_dependencies(
        raw_agent_nodes,
        "agent_nodes",
        aliases={
            **existing_aliases_by_key,
            **connector_aliases_by_key,
            **function_aliases_by_key,
            **agent_aliases_by_key,
            **analytics_aliases_by_key,
            **ontology_aliases_by_key,
        },
    )
    _validate_boundary_dependencies(
        payload.get("analytics_nodes") or [],
        "analytics_nodes",
        aliases={
            **existing_aliases_by_key,
            **connector_aliases_by_key,
            **function_aliases_by_key,
            **agent_aliases_by_key,
            **analytics_aliases_by_key,
            **ontology_aliases_by_key,
        },
    )
    _validate_boundary_dependencies(
        payload.get("ontology_nodes") or [],
        "ontology_nodes",
        aliases={
            **existing_aliases_by_key,
            **connector_aliases_by_key,
            **function_aliases_by_key,
            **agent_aliases_by_key,
            **analytics_aliases_by_key,
            **ontology_aliases_by_key,
        },
    )
    _validate_explicit_ontology_dependencies(
        payload.get("ontology_nodes") or [],
        existing_node_keys=existing_node_keys or set(),
    )
    _validate_boundary_dependencies(
        payload.get("writeback_nodes") or [],
        "writeback_nodes",
        aliases={
            **existing_aliases_by_key,
            **connector_aliases_by_key,
            **function_aliases_by_key,
            **agent_aliases_by_key,
            **analytics_aliases_by_key,
            **ontology_aliases_by_key,
            **writeback_aliases_by_key,
        },
    )


def _validate_explicit_ontology_dependencies(
    raw_nodes: list[Any],
    *,
    existing_node_keys: set[str],
) -> None:
    for index, raw_node in enumerate(raw_nodes):
        if not isinstance(raw_node, dict):
            continue
        node_key = str(raw_node.get("node_key") or "").strip()
        if node_key in existing_node_keys:
            continue
        node_type = str(raw_node.get("node_type") or "").strip()
        raw_config = raw_node.get("config")
        config: dict[str, Any] = raw_config if isinstance(raw_config, dict) else {}
        raw_dependencies = raw_node.get("dependencies")
        dependency_targets = (
            [
                _dependency_target(raw_dependency, dep_index)
                for dep_index, raw_dependency in enumerate(raw_dependencies)
            ]
            if isinstance(raw_dependencies, list)
            else []
        )
        upstream = str(config.get("upstream_node_key") or "").strip()
        if upstream and upstream not in dependency_targets:
            raise ValueError(
                f"ontology_nodes[{index}].dependencies must include "
                f"config.upstream_node_key {upstream!r}; upstream_node_key is "
                "the data source, dependencies are the run-order gates."
            )
        if dependency_targets:
            continue
        if not _ontology_node_requires_input_dependency(node_type, config):
            continue
        raise ValueError(
            f"ontology_nodes[{index}].dependencies is required for {node_type!r}. "
            "Pipeline does not infer action order from list position; "
            "name the input step and any wait-for steps explicitly."
        )


def _ontology_node_requires_input_dependency(
    node_type: str,
    config: dict[str, Any],
) -> bool:
    if node_type in {
        ManagedPipelineNodeType.GEOCODE.value,
        ManagedPipelineNodeType.WEB_ENRICH.value,
    }:
        return True
    return False


def _raw_node_keys(raw_nodes: list[Any], field: str) -> list[str]:
    node_keys: list[str] = []
    for index, raw in enumerate(raw_nodes):
        if not isinstance(raw, dict):
            raise ValueError(f"{field}[{index}] must be an object")
        node_key = str(raw.get("node_key") or "").strip()
        if not node_key:
            raise ValueError(f"{field}[{index}].node_key is required")
        node_keys.append(node_key)
    _raise_duplicate(node_keys, f"{field} node_key")
    return node_keys


def _validate_boundary_dependencies(
    raw_nodes: list[Any],
    field: str,
    *,
    aliases: dict[str, str],
) -> None:
    from backend.core.agent.workflow_automation.graph_builder import function_node_key

    for node_index, raw_node in enumerate(raw_nodes):
        if not isinstance(raw_node, dict):
            raise ValueError(f"{field}[{node_index}] must be an object")
        raw_dependencies = raw_node.get("dependencies")
        if raw_dependencies is None:
            continue
        if not isinstance(raw_dependencies, list):
            raise ValueError(f"{field}[{node_index}].dependencies must be a list")
        for dependency_index, raw_dependency in enumerate(raw_dependencies):
            target = _dependency_target(raw_dependency, dependency_index)
            if target not in aliases and function_node_key(target) not in aliases:
                known = ", ".join(sorted(aliases)) or "none"
                raise ValueError(
                    f"{field}[{node_index}].dependencies[{dependency_index}] "
                    f"references unknown node or function {target!r}. "
                    f"Dependencies must name node_keys of pipeline steps in "
                    f"this payload or already on the canvas (known: {known}). "
                    "Ontology Action names (e.g. send_approved_email) are "
                    "NOT pipeline steps - executing them belongs in an "
                    "ontology step's config, not a dependency."
                )
