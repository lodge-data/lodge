"""Managed-pipeline definition graph validation."""

from __future__ import annotations

import re
import uuid
from collections.abc import Sequence
from typing import Any

from sqlmodel import Session

from backend.models.pipelines import (
    ManagedPipelineNodeSpec,
    ManagedPipelineNodeType,
    ManagedPipelineTriggerSpec,
    ManagedPipelineTriggerType,
)
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines.errors import ManagedPipelineValidationError
from backend.modules.managed_pipelines.trigger_bindings import (
    resolve_trigger_value,
    resolve_validation_bindings,
    schema_declares_path,
    trigger_binding_paths,
    upstream_binding_node_keys,
)
from backend.modules.managed_pipelines.typed_io import (
    DOWNSTREAM_CONSUMER_KINDS,
    UPSTREAM_PRODUCER_KINDS,
    UpstreamLinkError,
    ensure_upstream_dependency,
    iter_upstream_links,
    validate_upstream_link,
)
from backend.modules.managed_pipelines.validation.agent_config import (
    normalize_legacy_agent_config,
)
from backend.modules.managed_pipelines.validation.refs import (
    CONNECTOR_NODE_CONFIG_KEY,
    coerce_uuid,
    normalize_transform_operation_overrides_for_pipeline,
    require_project_row,
    tenant_matches,
    validate_node_config,
)
from backend.modules.managed_pipelines.validation.triggers import validate_trigger_config

_KEY_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_.-]{0,127}$")
_EDGE_ON_FAILURE = {"continue", "stop_downstream"}
RETIRED_PIPELINE_NODE_TYPES = frozenset(
    {
        "ontology_materialization",
        "entity_resolution_run",
        "entity_resolution",
        "entity_resolution_entity",
    }
)


def normalize_draft_node_specs(
    nodes: Sequence[ManagedPipelineNodeSpec],
) -> list[ManagedPipelineNodeSpec]:
    """Prune retired nodes and canonicalize supported legacy node config."""

    active_nodes = [node for node in nodes if node.node_type not in RETIRED_PIPELINE_NODE_TYPES]
    retired_keys = {
        node.node_key for node in nodes if node.node_type in RETIRED_PIPELINE_NODE_TYPES
    }
    for node in active_nodes:
        node.dependencies = [dep for dep in node.dependencies if dep.node_key not in retired_keys]
        if node.node_type == ManagedPipelineNodeType.AGENT_RUN.value:
            node.config = normalize_legacy_agent_config(node.config)
        if node.node_type == ManagedPipelineNodeType.TRANSFORM_RUN.value and node.config.get(
            "operation_config_overrides"
        ) in (None, {}):
            node.config.pop("operation_config_overrides", None)
    return active_nodes


def validate_pipeline_graph(
    session: Session,
    *,
    project: Project,
    nodes: Sequence[ManagedPipelineNodeSpec],
    triggers: Sequence[ManagedPipelineTriggerSpec],
) -> None:
    _validate_graph_shape(nodes)
    _validate_trigger_keys(triggers)
    # Before any step is checked: a step that reads trigger data cannot be
    # validated, or run, without a trigger that receives that data.
    _validate_trigger_bindings(nodes, triggers)
    node_keys = {node.node_key for node in nodes}
    external_test_payloads: list[dict[str, Any]] = []
    for trigger in triggers:
        test_payload = trigger.config.get("test_payload")
        if (
            trigger.enabled
            and trigger.trigger_type == ManagedPipelineTriggerType.WEBHOOK.value
            and isinstance(test_payload, dict)
        ):
            external_test_payloads.append(test_payload)
    for node in nodes:
        # A disabled needs-configuration placeholder (generation's
        # build-don't-block normalization, e.g. an email notification with
        # no delivery_destination yet) saves as a draft the operator
        # finishes in the inspector; full validation resumes the moment the
        # node is enabled.
        if (
            node.enabled is False
            and isinstance(node.config, dict)
            and node.config.get("configuration_required") is True
        ):
            continue
        placeholders = sorted(_configuration_placeholders(node.config))
        if placeholders:
            raise ManagedPipelineValidationError(
                f"node {node.node_key!r} contains unresolved configuration placeholders: "
                + ", ".join(placeholders)
            )
        binding_paths = trigger_binding_paths(node.config)
        if binding_paths and external_test_payloads:
            for test_payload in external_test_payloads:
                validate_node_config(
                    session,
                    project,
                    node.model_copy(
                        update={
                            "config": resolve_validation_bindings(
                                resolve_trigger_value(node.config, test_payload)
                            )
                        }
                    ),
                )
        else:
            validate_node_config(
                session,
                project,
                node.model_copy(update={"config": resolve_validation_bindings(node.config)}),
            )
    _validate_upstream_links(session, project, nodes)
    for trigger in triggers:
        validate_trigger_config(session, project, trigger, node_keys)
    _validate_upstream_bindings(nodes)
    _validate_connector_sync_trigger_coverage(nodes, triggers)
    _validate_connector_event_triggers(nodes, triggers)


def _configuration_placeholders(value: Any) -> set[str]:
    if isinstance(value, str):
        return {value} if value.startswith("CONFIGURE_") else set()
    if isinstance(value, dict):
        return set().union(*(_configuration_placeholders(child) for child in value.values()))
    if isinstance(value, list):
        return set().union(*(_configuration_placeholders(child) for child in value))
    return set()


def _validate_trigger_bindings(
    nodes: Sequence[ManagedPipelineNodeSpec],
    triggers: Sequence[ManagedPipelineTriggerSpec],
) -> None:
    readers = {
        node.node_key: found for node in nodes if (found := trigger_binding_paths(node.config))
    }
    paths = set().union(*readers.values())
    if not paths:
        return
    steps = ", ".join(sorted(readers))
    fields = ", ".join(sorted(paths))
    enabled = [trigger for trigger in triggers if trigger.enabled]
    if not enabled:
        raise ManagedPipelineValidationError(
            f"Steps {steps} use data that an outside system sends ({fields}). Keep a "
            '"When an outside system sends data" trigger turned on, or change those '
            "steps first."
        )
    non_webhook = [trigger.trigger_key for trigger in enabled if trigger.trigger_type != "webhook"]
    if non_webhook:
        raise ManagedPipelineValidationError(
            f"Steps {steps} use data that an outside system sends ({fields}), which "
            f"the {', '.join(sorted(non_webhook))} trigger cannot provide. Start this "
            "pipeline when an outside system sends data, or change those steps first."
        )
    for trigger in enabled:
        schema = trigger.config.get("payload_schema")
        if not isinstance(schema, dict):
            continue
        missing = sorted(path for path in paths if not schema_declares_path(schema, path))
        if missing:
            raise ManagedPipelineValidationError(
                f"trigger {trigger.trigger_key!r} payload_schema does not declare bindings: "
                + ", ".join(missing)
            )


def _validate_upstream_bindings(nodes: Sequence[ManagedPipelineNodeSpec]) -> None:
    node_keys = {node.node_key for node in nodes}
    for node in nodes:
        refs = upstream_binding_node_keys(node.config)
        dependencies = {dependency.node_key for dependency in node.dependencies}
        missing = sorted(refs - node_keys)
        if missing:
            raise ManagedPipelineValidationError(
                f"node {node.node_key!r} references unknown upstream nodes: " + ", ".join(missing)
            )
        disconnected = sorted(refs - dependencies)
        if disconnected:
            raise ManagedPipelineValidationError(
                f"node {node.node_key!r} must depend on its $upstream binding nodes: "
                + ", ".join(disconnected)
            )


def _validate_graph_shape(nodes: Sequence[ManagedPipelineNodeSpec]) -> None:
    node_keys: set[str] = set()
    dependency_map: dict[str, list[str]] = {}

    for node in nodes:
        if not _KEY_RE.match(node.node_key):
            raise ManagedPipelineValidationError(
                f"node_key {node.node_key!r} must start with a letter and contain only "
                "letters, numbers, '_', '.', or '-'"
            )
        if node.node_key in node_keys:
            raise ManagedPipelineValidationError(f"duplicate node_key {node.node_key!r}")
        node_keys.add(node.node_key)
        seen_deps: set[str] = set()
        deps: list[str] = []
        for dep in node.dependencies:
            if dep.node_key == node.node_key:
                raise ManagedPipelineValidationError(
                    f"node {node.node_key!r} cannot depend on itself"
                )
            if dep.on_failure not in _EDGE_ON_FAILURE:
                raise ManagedPipelineValidationError(
                    f"dependency on_failure must be one of {sorted(_EDGE_ON_FAILURE)}"
                )
            if dep.node_key in seen_deps:
                raise ManagedPipelineValidationError(
                    f"node {node.node_key!r} repeats dependency {dep.node_key!r}"
                )
            seen_deps.add(dep.node_key)
            deps.append(dep.node_key)
        dependency_map[node.node_key] = deps

    for node_key, deps in dependency_map.items():
        missing = sorted(dep for dep in deps if dep not in node_keys)
        if missing:
            raise ManagedPipelineValidationError(
                f"node {node_key!r} depends on unknown nodes: {missing}"
            )

    visiting: list[str] = []
    visited: set[str] = set()

    def visit(node_key: str) -> None:
        if node_key in visited:
            return
        if node_key in visiting:
            cycle = " -> ".join([*visiting[visiting.index(node_key) :], node_key])
            raise ManagedPipelineValidationError(
                "pipeline graph contains a dependency cycle: "
                f"{cycle}. Remove the backward edge - loops belong to the "
                "operations' state machines, not pipeline dependencies."
            )
        visiting.append(node_key)
        for dep_key in dependency_map[node_key]:
            visit(dep_key)
        visiting.remove(node_key)
        visited.add(node_key)

    for node_key in node_keys:
        visit(node_key)


def _validate_trigger_keys(triggers: Sequence[ManagedPipelineTriggerSpec]) -> None:
    trigger_keys: set[str] = set()
    for trigger in triggers:
        if not _KEY_RE.match(trigger.trigger_key):
            raise ManagedPipelineValidationError(
                f"trigger_key {trigger.trigger_key!r} must start with a letter and contain only "
                "letters, numbers, '_', '.', or '-'"
            )
        if trigger.trigger_key in trigger_keys:
            raise ManagedPipelineValidationError(f"duplicate trigger_key {trigger.trigger_key!r}")
        trigger_keys.add(trigger.trigger_key)


def _validate_upstream_links(
    session: Session,
    project: Project,
    nodes: Sequence[ManagedPipelineNodeSpec],
) -> None:
    by_key = {node.node_key: node for node in nodes}
    enabled_nodes = [node for node in nodes if node.enabled]

    try:
        links = iter_upstream_links(enabled_nodes)
    except UpstreamLinkError as exc:
        raise ManagedPipelineValidationError(str(exc)) from exc

    for downstream, upstream_key in links:
        if downstream.node_type not in DOWNSTREAM_CONSUMER_KINDS:
            raise ManagedPipelineValidationError(
                f"node {downstream.node_key!r} of type {downstream.node_type!r} does "
                "not support upstream_node_key"
            )
        if upstream_key == downstream.node_key:
            raise ManagedPipelineValidationError(
                f"node {downstream.node_key!r} cannot declare itself as upstream"
            )
        upstream = by_key.get(upstream_key)
        if upstream is None:
            raise ManagedPipelineValidationError(
                f"node {downstream.node_key!r} upstream_node_key references unknown "
                f"node {upstream_key!r}"
            )
        if upstream.node_type not in UPSTREAM_PRODUCER_KINDS:
            raise ManagedPipelineValidationError(
                f"node {downstream.node_key!r} upstream_node_key points at "
                f"{upstream_key!r}, whose node_type {upstream.node_type!r} cannot be "
                "wired as a typed upstream"
            )
        try:
            validate_upstream_link(
                session,
                downstream=downstream,
                upstream=upstream,
                project=project,
            )
        except UpstreamLinkError as exc:
            raise ManagedPipelineValidationError(str(exc)) from exc

        ensure_upstream_dependency(downstream, upstream_key)

    _validate_graph_shape(nodes)


def _validate_connector_sync_trigger_coverage(
    nodes: Sequence[ManagedPipelineNodeSpec],
    triggers: Sequence[ManagedPipelineTriggerSpec],
) -> None:
    completion_connector_ids: set[uuid.UUID] = set()
    for trigger in triggers:
        if trigger.trigger_type != "connector_completion":
            continue
        raw_connector_id = (trigger.config or {}).get("connector_id")
        if raw_connector_id is None:
            continue
        completion_connector_ids.add(coerce_uuid(raw_connector_id, "connector_id"))

    for node in nodes:
        if node.node_type != "connector_sync":
            continue
        if not node.enabled:
            continue
        config = node.config or {}
        if config.get("dispatch_mode") == "pipeline":
            continue
        raw_connector_id = config.get("connector_id")
        if raw_connector_id is None:
            continue
        connector_id = coerce_uuid(raw_connector_id, "connector_id")
        if connector_id not in completion_connector_ids:
            raise ManagedPipelineValidationError(
                f"connector_sync node {node.node_key!r} requires a "
                "connector_completion trigger for the same connector_id"
            )


def _validate_connector_event_triggers(
    nodes: Sequence[ManagedPipelineNodeSpec],
    triggers: Sequence[ManagedPipelineTriggerSpec],
) -> None:
    """Webhook events are read by this pipeline's own sync step for that connection."""
    synced = {
        coerce_uuid((node.config or {}).get("connector_id"), "connector_id")
        for node in nodes
        if node.node_type == "connector_sync"
        and node.enabled
        and (node.config or {}).get("connector_id") is not None
    }
    for trigger in triggers:
        if trigger.trigger_type != ManagedPipelineTriggerType.CONNECTOR_EVENT.value:
            continue
        connector_id = coerce_uuid((trigger.config or {}).get("connector_id"), "connector_id")
        if trigger.enabled and connector_id not in synced:
            raise ManagedPipelineValidationError(
                f"trigger {trigger.trigger_key!r} starts this pipeline when its connection "
                "receives events, so the pipeline needs an enabled sync step for that "
                "connection."
            )


__all__ = [
    "CONNECTOR_NODE_CONFIG_KEY",
    "coerce_uuid",
    "normalize_draft_node_specs",
    "normalize_transform_operation_overrides_for_pipeline",
    "require_project_row",
    "tenant_matches",
    "validate_pipeline_graph",
]
