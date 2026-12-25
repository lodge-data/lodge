"""Node/trigger spec construction helpers for the managed-pipeline graph builder.

Split out of ``graph_builder`` (which retains the ``workflow_nodes`` /
``workflow_triggers`` orchestration entrypoints); this module builds the
typed ``ManagedPipeline*Spec`` objects from raw payload dicts and resolves
dependency aliases and node keys.
"""

from __future__ import annotations

from typing import Any

from backend.core.agent.workflow_automation.function_payload import dict_or_empty
from backend.models.pipelines.enums import ManagedPipelineTriggerType
from backend.models.pipelines.schemas import (
    ManagedPipelineDependencySpec,
    ManagedPipelineNodeSpec,
    ManagedPipelineTriggerSpec,
)


def _function_dependencies(
    spec: dict[str, Any],
    aliases: dict[str, str],
) -> list[ManagedPipelineDependencySpec]:
    raw_dependencies = spec.get("dependencies")
    if raw_dependencies is None:
        raw_dependencies = spec.get("depends_on")
    if raw_dependencies is None:
        return []
    if not isinstance(raw_dependencies, list):
        raise ValueError("function dependencies must be a list")
    dependencies: list[ManagedPipelineDependencySpec] = []
    for index, raw in enumerate(raw_dependencies):
        if isinstance(raw, str):
            dependencies.append(
                ManagedPipelineDependencySpec(
                    node_key=_resolve_dependency_alias(raw, aliases, index)
                )
            )
            continue
        if not isinstance(raw, dict):
            raise ValueError(f"function dependencies[{index}] must be a string or object")
        target = raw.get("node_key") or raw.get("key") or raw.get("function_key")
        dependencies.append(
            ManagedPipelineDependencySpec(
                node_key=_resolve_dependency_alias(str(target or ""), aliases, index),
                required=bool(raw.get("required", True)),
                on_failure=str(raw.get("on_failure") or "stop_downstream"),
                include_upstream=bool(raw.get("include_upstream", False)),
            )
        )
    return dependencies


def _resolve_dependency_alias(raw: str, aliases: dict[str, str], index: int) -> str:
    key = raw.strip()
    if not key:
        raise ValueError(f"node dependencies[{index}] target is required")
    resolved = aliases.get(key) or aliases.get(function_node_key(key))
    if resolved is None:
        raise ValueError(
            f"node dependencies[{index}] references unknown node or function {key!r}"
        )
    return resolved


def node_type_supports_upstream_key(node_type: str) -> bool:
    """True when the node type's runtime reads config.upstream_node_key."""

    from backend.modules.managed_pipelines.nodes.base import base_definition_for_node_type
    from backend.modules.managed_pipelines.typed_io import UPSTREAM_KEY

    definition = base_definition_for_node_type(node_type)
    return definition is not None and UPSTREAM_KEY in definition.optional_config


def _apply_single_upstream_config(spec: ManagedPipelineNodeSpec) -> None:
    """Mirror addPipelineCanvasEdge: store a lone dependency as the typed upstream.

    Consumer node types (geocode, web_enrich)
    read their input rows from ``config.upstream_node_key``. When a generated
    node has exactly one dependency and no explicit upstream, wire that
    dependency as the upstream so the runtime consumes the intended rows and
    A consumer passes its "upstream_node_key"
    config validation.
    """
    from backend.modules.managed_pipelines.typed_io import UPSTREAM_KEY

    if len(spec.dependencies) != 1:
        return
    if not node_type_supports_upstream_key(spec.node_type):
        return
    config = dict(spec.config or {})
    if str(config.get(UPSTREAM_KEY) or "").strip():
        return
    config[UPSTREAM_KEY] = spec.dependencies[0].node_key
    spec.config = config


def _node_spec(
    raw: Any,
    dependency_aliases: dict[str, str] | None = None,
) -> ManagedPipelineNodeSpec:
    if not isinstance(raw, dict):
        raise ValueError("node specs must be objects")
    return ManagedPipelineNodeSpec(
        node_key=str(raw["node_key"]),
        node_type=str(raw["node_type"]),
        display_name=raw.get("display_name"),
        config=dict_or_empty(raw.get("config")),
        dependencies=_node_dependencies(
            raw.get("dependencies"),
            dependency_aliases or {},
        ),
        position=dict_or_empty(raw.get("position")),
        enabled=bool(raw.get("enabled", True)),
    )


def _node_dependencies(
    raw_dependencies: Any,
    aliases: dict[str, str],
) -> list[ManagedPipelineDependencySpec]:
    if raw_dependencies is None:
        return []
    if not isinstance(raw_dependencies, list):
        raise ValueError("node dependencies must be a list")
    dependencies: list[ManagedPipelineDependencySpec] = []
    for index, raw in enumerate(raw_dependencies):
        if isinstance(raw, str):
            dependencies.append(
                ManagedPipelineDependencySpec(
                    node_key=_resolve_dependency_alias(raw, aliases, index)
                )
            )
            continue
        if not isinstance(raw, dict):
            raise ValueError(f"node dependencies[{index}] must be a string or object")
        target = raw.get("node_key") or raw.get("key") or raw.get("function_key")
        dependencies.append(
            ManagedPipelineDependencySpec(
                node_key=_resolve_dependency_alias(str(target or ""), aliases, index),
                required=bool(raw.get("required", True)),
                on_failure=str(raw.get("on_failure") or "stop_downstream"),
                include_upstream=bool(raw.get("include_upstream", False)),
            )
        )
    return dependencies


def _trigger_spec(raw: Any, fallback_schedule: str = "") -> ManagedPipelineTriggerSpec:
    if not isinstance(raw, dict):
        raise ValueError("trigger specs must be objects")
    trigger_type = str(raw.get("trigger_type") or "").strip()
    if not trigger_type:
        raise ValueError("trigger specs require trigger_type")
    trigger_key = str(raw.get("trigger_key") or "").strip()
    if not trigger_key:
        trigger_key = _default_trigger_key(trigger_type)
    config = dict_or_empty(raw.get("config"))
    # A cron trigger requires config.schedule. The model sometimes puts the cron
    # string under an alternate key or only at the payload's top-level
    # schedule_cron; backfill it so a valid intent isn't rejected as "missing
    # required config keys: ['schedule']".
    if trigger_type == ManagedPipelineTriggerType.CRON.value:
        derived = _first_nonempty(
            config.get("schedule"),
            config.get("cron"),
            config.get("expression"),
            config.get("schedule_cron"),
            raw.get("schedule_cron"),
            fallback_schedule,
        )
        # ``cron``, ``expression``, and ``schedule_cron`` are input aliases,
        # not managed-pipeline config keys. Always remove them, including when
        # a canonical schedule was already present; otherwise the downstream
        # validator rejects an otherwise valid trigger as having unsupported
        # keys.
        config = {
            key: value
            for key, value in config.items()
            if key not in {"cron", "expression", "schedule_cron"}
        }
        if derived:
            config["schedule"] = derived
    return ManagedPipelineTriggerSpec(
        trigger_key=trigger_key,
        trigger_type=trigger_type,
        display_name=raw.get("display_name"),
        config=config,
        enabled=bool(raw.get("enabled", True)),
    )


def _first_nonempty(*values: Any) -> str:
    for value in values:
        text = str(value or "").strip()
        if text:
            return text
    return ""


def _default_trigger_key(trigger_type: str) -> str:
    if trigger_type == ManagedPipelineTriggerType.MANUAL.value:
        return "manual"
    if trigger_type == ManagedPipelineTriggerType.CRON.value:
        return "schedule"
    safe = "".join(
        char if char.isalnum() or char in "_.-" else "-"
        for char in trigger_type.strip()
    )
    return safe[:128] or "trigger"


def function_node_key(value: str) -> str:
    safe = "".join(char if char.isalnum() or char in "_.-" else "-" for char in value.strip())
    if not safe or not safe[0].isalpha():
        safe = f"function-{safe or 'run'}"
    return safe[:128]


def agent_node_key(value: str) -> str:
    safe = "".join(char if char.isalnum() or char in "_.-" else "-" for char in value.strip())
    if not safe or not safe[0].isalpha():
        safe = f"agent-{safe or 'task'}"
    if not safe.startswith("agent_") and not safe.startswith("agent-"):
        safe = f"agent-{safe}"
    return safe[:128]
