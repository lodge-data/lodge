"""Build managed-pipeline node and trigger specs from automation payloads.

Spec/dependency construction helpers (raw payload dict -> typed
``ManagedPipeline*Spec``) live in ``graph_builder_specs`` and are re-exported
here so this module stays the single import surface for graph building.
"""

from __future__ import annotations

from typing import Any

from backend.core.agent.workflow_automation.function_payload import dict_or_empty
from backend.core.agent.workflow_automation.graph_builder_specs import (
    _apply_single_upstream_config,
    _function_dependencies,
    _node_spec,
    _trigger_spec,
    agent_node_key,
    function_node_key,
    node_type_supports_upstream_key,
)
from backend.core.agent.workflow_automation.pipeline_trigger_policy import (
    dedupe_stream_triggers,
    ensure_connector_completion_triggers,
)
from backend.models.automation import Function, WorkflowAgentTask
from backend.models.pipelines.enums import ManagedPipelineTriggerType
from backend.models.pipelines.schemas import (
    ManagedPipelineDependencySpec,
    ManagedPipelineNodeSpec,
    ManagedPipelineTriggerSpec,
)

__all__ = [
    "workflow_nodes",
    "workflow_triggers",
    "function_node_key",
    "agent_node_key",
    "node_type_supports_upstream_key",
]


def workflow_nodes(
    payload: dict[str, Any],
    functions: dict[str, Function],
    function_specs: list[dict[str, Any]],
    agent_tasks: dict[str, WorkflowAgentTask] | None = None,
    agent_specs: list[dict[str, Any]] | None = None,
    existing_node_keys: set[str] | None = None,
) -> list[ManagedPipelineNodeSpec]:
    nodes: list[ManagedPipelineNodeSpec] = []
    agent_tasks = agent_tasks or {}
    agent_specs = agent_specs or []
    connector_payloads = payload.get("connector_nodes") or []
    connector_ids = _connector_ids(connector_payloads)
    stream_connector_ids = _stream_trigger_connector_ids(payload, connector_ids)
    connector_aliases = {
        str(raw.get("node_key")): str(raw.get("node_key"))
        for raw in connector_payloads
        if isinstance(raw, dict) and raw.get("node_key")
    }
    for raw in connector_payloads:
        nodes.append(
            _node_spec(
                _connector_node_stream_defaults(raw, stream_connector_ids),
                connector_aliases,
            )
        )

    connector_node_keys = {node.node_key for node in nodes}
    function_node_keys = {key: function_node_key(key) for key in functions}
    agent_node_keys = {
        key: str(spec.get("node_key") or agent_node_key(key))
        for key, spec in zip(agent_tasks, agent_specs, strict=False)
    }
    analytics_payloads = payload.get("analytics_nodes") or []
    analytics_node_keys = [
        str(raw.get("node_key"))
        for raw in analytics_payloads
        if isinstance(raw, dict) and raw.get("node_key")
    ]
    analytics_node_key_set = set(analytics_node_keys)
    ontology_payloads = payload.get("ontology_nodes") or []
    ontology_node_keys = [
        str(raw.get("node_key"))
        for raw in ontology_payloads
        if isinstance(raw, dict) and raw.get("node_key")
    ]
    ontology_node_key_set = set(ontology_node_keys)
    dependency_aliases = {
        # Nodes already on the canvas survive updates (merge semantics), so
        # generated nodes may depend on them.
        **{node_key: node_key for node_key in (existing_node_keys or set())},
        **{key: node_key for key, node_key in function_node_keys.items()},
        **{node_key: node_key for node_key in function_node_keys.values()},
        **{key: node_key for key, node_key in agent_node_keys.items()},
        **{node_key: node_key for node_key in agent_node_keys.values()},
        **{node_key: node_key for node_key in connector_node_keys},
        **{node_key: node_key for node_key in analytics_node_keys},
        **{node_key: node_key for node_key in ontology_node_keys},
    }
    specs_by_key = {
        str(spec.get("key") or function.name): spec
        for spec, function in zip(function_specs, functions.values(), strict=False)
        if isinstance(spec, dict)
    }
    referenced_node_dependencies: set[str] = set()
    referenced_agent_dependencies: set[str] = set()
    previous_key: str | None = nodes[-1].node_key if nodes else None
    for key, function in functions.items():
        node_key = function_node_keys[key]
        function_spec = specs_by_key.get(key, {})
        dependencies = _function_dependencies(function_spec, dependency_aliases)
        referenced_node_dependencies.update(
            dep.node_key for dep in dependencies if dep.node_key in function_node_keys.values()
        )
        referenced_agent_dependencies.update(
            dep.node_key for dep in dependencies if dep.node_key in agent_node_keys.values()
        )
        has_explicit_dependencies = (
            "dependencies" in function_spec or "depends_on" in function_spec
        )
        raw_dependencies = (
            dependencies
            if dependencies or has_explicit_dependencies
            else ([ManagedPipelineDependencySpec(node_key=previous_key)] if previous_key else [])
        )
        nodes.append(
            ManagedPipelineNodeSpec(
                node_key=node_key,
                node_type="function_run",
                display_name=function.name,
                config=_function_node_config(function, specs_by_key.get(key, {})),
                dependencies=raw_dependencies,
                position={},
                enabled=True,
            )
        )
        previous_key = node_key

    agent_specs_by_key = {
        str(spec.get("key") or spec.get("node_key") or task.name): spec
        for spec, task in zip(agent_specs, agent_tasks.values(), strict=False)
        if isinstance(spec, dict)
    }
    for key, task in agent_tasks.items():
        node_key = agent_node_keys[key]
        spec = agent_specs_by_key.get(key, {})
        dependencies = _function_dependencies(spec, dependency_aliases)
        has_explicit_dependencies = "dependencies" in spec or "depends_on" in spec
        must_remain_upstream = node_key in referenced_agent_dependencies
        raw_dependencies = (
            dependencies
            if dependencies or has_explicit_dependencies or must_remain_upstream
            else ([ManagedPipelineDependencySpec(node_key=previous_key)] if previous_key else [])
        )
        nodes.append(
            ManagedPipelineNodeSpec(
                node_key=node_key,
                node_type="agent_run",
                display_name=(
                    spec.get("display_name")
                    or spec.get("name")
                    or task.name
                ),
                config=_agent_node_config(task, spec),
                dependencies=raw_dependencies,
                position={},
                enabled=True,
            )
        )
        previous_key = node_key

    referenced_analytics_dependencies: set[str] = set()
    for raw in analytics_payloads:
        analytics_spec = _node_spec(raw, dependency_aliases)
        referenced_analytics_dependencies.update(
            dep.node_key
            for dep in analytics_spec.dependencies
            if dep.node_key in analytics_node_key_set
        )
        if previous_key and not analytics_spec.dependencies:
            analytics_spec.dependencies = [ManagedPipelineDependencySpec(node_key=previous_key)]
        analytics_spec.position = {}
        nodes.append(analytics_spec)
        previous_key = analytics_spec.node_key

    for raw in ontology_payloads:
        ontology_spec = _node_spec(raw, dependency_aliases)
        _apply_single_upstream_config(ontology_spec)
        ontology_spec.position = {}
        nodes.append(ontology_spec)
        previous_key = ontology_spec.node_key

    # An ontology node is terminal only when no built node (its own chain, an
    # agent summarizer, analytics, ...) consumes it.
    referenced_ontology_dependencies = {
        dep.node_key
        for node in nodes
        for dep in node.dependencies
        if dep.node_key in ontology_node_key_set
    }

    terminal_function_keys = [
        node_key
        for node_key in function_node_keys.values()
        if node_key not in referenced_node_dependencies
    ]
    terminal_agent_keys = [
        node_key
        for node_key in agent_node_keys.values()
        if node_key not in referenced_agent_dependencies
    ]
    terminal_analytics_keys = [
        node_key
        for node_key in analytics_node_keys
        if node_key not in referenced_analytics_dependencies
    ]
    terminal_ontology_keys = [
        node_key
        for node_key in ontology_node_keys
        if node_key not in referenced_ontology_dependencies
    ]
    default_writeback_dependencies = (
        terminal_ontology_keys
        or terminal_analytics_keys
        or terminal_agent_keys
        or terminal_function_keys
        or ([previous_key] if previous_key else [])
    )
    for raw in payload.get("writeback_nodes") or []:
        writeback_spec = _node_spec(raw, dependency_aliases)
        if default_writeback_dependencies and not writeback_spec.dependencies:
            writeback_spec.dependencies = [
                ManagedPipelineDependencySpec(node_key=node_key)
                for node_key in default_writeback_dependencies
            ]
        nodes.append(writeback_spec)
    return nodes


def workflow_triggers(payload: dict[str, Any]) -> list[ManagedPipelineTriggerSpec]:
    fallback_schedule = str(payload.get("schedule_cron") or "").strip()
    raw_triggers = payload.get("triggers")
    if isinstance(raw_triggers, list) and raw_triggers:
        triggers = [_trigger_spec(raw, fallback_schedule) for raw in raw_triggers]
        has_webhook = any(
            trigger.trigger_type == ManagedPipelineTriggerType.WEBHOOK.value
            for trigger in triggers
        )
        if not has_webhook and not any(
            trigger.trigger_type == ManagedPipelineTriggerType.MANUAL.value
            for trigger in triggers
        ):
            triggers.insert(
                0,
                ManagedPipelineTriggerSpec(
                    trigger_key="manual",
                    trigger_type=ManagedPipelineTriggerType.MANUAL.value,
                    display_name="Manual run",
                    config={},
                    enabled=True,
                ),
            )
        ensure_connector_completion_triggers(triggers, payload.get("connector_nodes") or [])
        return dedupe_stream_triggers(triggers, payload.get("connector_nodes") or [])
    triggers = [
        ManagedPipelineTriggerSpec(
            trigger_key="manual",
            trigger_type=ManagedPipelineTriggerType.MANUAL.value,
            display_name="Manual run",
            config={},
            enabled=True,
        )
    ]
    schedule = str(payload.get("schedule_cron") or "").strip()
    if schedule:
        triggers.append(
            ManagedPipelineTriggerSpec(
                trigger_key="schedule",
                trigger_type=ManagedPipelineTriggerType.CRON.value,
                display_name="Scheduled run",
                config={"schedule": schedule},
                enabled=True,
            )
        )
    ensure_connector_completion_triggers(triggers, payload.get("connector_nodes") or [])
    return dedupe_stream_triggers(triggers, payload.get("connector_nodes") or [])


def _stream_trigger_connector_ids(
    payload: dict[str, Any],
    available_connector_ids: list[str],
) -> set[str]:
    stream_connector_ids: set[str] = set()
    raw_triggers = payload.get("triggers")
    if not isinstance(raw_triggers, list):
        return stream_connector_ids
    for raw in raw_triggers:
        if not isinstance(raw, dict):
            continue
        trigger_type = str(raw.get("trigger_type") or raw.get("type") or "").strip()
        if trigger_type != ManagedPipelineTriggerType.STREAM.value:
            continue
        raw_config = raw.get("config")
        config: dict[str, Any] = raw_config if isinstance(raw_config, dict) else {}
        connector_id = str(config.get("connector_id") or "").strip()
        if connector_id:
            stream_connector_ids.add(connector_id)
        elif len(available_connector_ids) == 1:
            stream_connector_ids.add(available_connector_ids[0])
    return stream_connector_ids


def _connector_ids(raw_connector_nodes: list[Any]) -> list[str]:
    connector_ids: list[str] = []
    for raw in raw_connector_nodes:
        if not isinstance(raw, dict) or raw.get("node_type") != "connector_sync":
            continue
        raw_config = raw.get("config")
        config: dict[str, Any] = raw_config if isinstance(raw_config, dict) else {}
        connector_id = str(config.get("connector_id") or "").strip()
        if connector_id and connector_id not in connector_ids:
            connector_ids.append(connector_id)
    return connector_ids


def _connector_node_stream_defaults(raw: Any, stream_connector_ids: set[str]) -> Any:
    if not isinstance(raw, dict) or not stream_connector_ids:
        return raw
    raw_config = raw.get("config")
    config: dict[str, Any] = raw_config if isinstance(raw_config, dict) else {}
    connector_id = str(config.get("connector_id") or "").strip()
    if not connector_id or connector_id not in stream_connector_ids:
        return raw
    next_raw = dict(raw)
    next_config = dict(config)
    next_config.setdefault("dispatch_mode", "pipeline")
    next_raw["config"] = next_config
    return next_raw


def _function_node_config(
    function: Function,
    spec: dict[str, Any],
) -> dict[str, Any]:
    config: dict[str, Any] = {
        "function_id": str(function.id),
        "settings": dict_or_empty(spec.get("settings")),
    }
    input_assets = spec.get("input_assets")
    if isinstance(input_assets, list):
        config["static_input_assets"] = [
            item for item in input_assets if isinstance(item, dict)
        ]
    return config


def _agent_node_config(
    task: WorkflowAgentTask,
    spec: dict[str, Any],
) -> dict[str, Any]:
    config: dict[str, Any] = {
        "agent_task_id": str(task.id),
        "settings": dict_or_empty(spec.get("settings")),
    }
    input_assets = spec.get("input_assets")
    if isinstance(input_assets, list):
        config["static_input_assets"] = [
            item for item in input_assets if isinstance(item, dict)
        ]
    output_name = spec.get("output_name")
    if isinstance(output_name, str) and output_name.strip():
        config["output_name"] = output_name.strip()
    return config
