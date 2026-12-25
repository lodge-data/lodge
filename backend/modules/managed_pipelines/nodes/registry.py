"""Managed-pipeline node registry lookup helpers."""

from __future__ import annotations

from typing import Any, Iterable

from backend.core.connectors.sources import SourceRegistry
from backend.core.connectors.sources.registry import SourceRegistryError
from backend.models.pipelines import ManagedPipelineNodeType
from backend.modules.managed_pipelines.nodes.base import (
    BASE_NODE_DEFINITIONS,
    base_definition_for_node_type,
)
from backend.modules.managed_pipelines.nodes.connectors import connector_node_definition
from backend.modules.managed_pipelines.nodes.transforms import transform_node_definition
from backend.modules.managed_pipelines.nodes.types import PipelineNodeDefinition
from backend.modules.transforms.operation_registry import (
    OPERATION_KIND_CODE,
    list_operation_specs,
)


def list_node_definitions() -> tuple[PipelineNodeDefinition, ...]:
    definitions: list[PipelineNodeDefinition] = []
    for connector_type in SourceRegistry.list_types():
        try:
            definitions.append(connector_node_definition(connector_type))
        except (NotImplementedError, SourceRegistryError):
            continue

    for spec in list_operation_specs():
        if spec.kind == OPERATION_KIND_CODE:
            for transform_kind in spec.allowed_transform_kinds:
                definitions.append(
                    transform_node_definition(
                        transform_kind=transform_kind,
                        operation_kind=spec.kind,
                        label=transform_kind.upper()
                        if transform_kind == "sql"
                        else transform_kind.title(),
                        description=spec.description,
                        managed_execution=spec.managed_execution,
                        config_schema=spec.config_schema,
                    )
                )
            continue

    definitions.extend(BASE_NODE_DEFINITIONS)
    return tuple(sorted(definitions, key=lambda item: (item.category, item.label, item.key)))


def definition_for_node_config(
    node_type: str,
    config: dict[str, Any],
) -> PipelineNodeDefinition | None:
    if node_type == ManagedPipelineNodeType.CONNECTOR_SYNC.value:
        connector_type = config.get("connector_type")
        if isinstance(connector_type, str) and connector_type:
            try:
                return connector_node_definition(connector_type)
            except (NotImplementedError, SourceRegistryError):
                return None
    if node_type == ManagedPipelineNodeType.TRANSFORM_RUN.value:
        transform_kind = config.get("transform_kind")
        operation_kind = config.get("operation_kind")
        if isinstance(transform_kind, str) and isinstance(operation_kind, str):
            for definition in list_node_definitions():
                if (
                    definition.node_type == node_type
                    and definition.default_config.get("transform_kind") == transform_kind
                    and definition.default_config.get("operation_kind") == operation_kind
                ):
                    return definition
    candidates = [item for item in BASE_NODE_DEFINITIONS if item.node_type == node_type]
    # A definition that names a concrete mode wins for that mode; the generic one
    # serves every other config.
    mode = config.get("mode")
    for definition in candidates:
        if definition.concrete_type is not None and definition.default_config.get("mode") == mode:
            return definition
    return next((item for item in candidates if item.concrete_type is None), None)


def node_produces_assets(node_type: str, config: dict[str, Any]) -> bool:
    """Whether a step materializes assets, and so may name its own output folder."""
    definition = definition_for_node_config(node_type, config) or base_definition_for_node_type(
        node_type
    )
    return definition is not None and bool(definition.materialized_asset_kinds)


def node_definitions_payload(
    definitions: Iterable[PipelineNodeDefinition] | None = None,
) -> list[dict[str, Any]]:
    return [definition.to_dict() for definition in (definitions or list_node_definitions())]


__all__ = [
    "definition_for_node_config",
    "list_node_definitions",
    "node_definitions_payload",
    "node_produces_assets",
]
