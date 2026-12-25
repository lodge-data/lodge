"""Managed-pipeline node definition types."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

NodeCategory = Literal[
    "analytics",
    "connector",
    "transform",
    "quality",
    "notification",
    "output",
    "function",
    "operation",
    "agent",
    "model",
]

# The Library folder a step's new output assets land in. Every step that
# materializes assets accepts it; the pipeline's output folder is the default.
STEP_OUTPUT_FOLDER_KEY = "output_folder_id"


@dataclass(frozen=True)
class PipelineNodePort:
    key: str
    label: str
    asset_kind: str
    direction: Literal["input", "output"]
    cardinality: Literal["one", "many"] = "one"
    required: bool = True
    binding_config_key: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "label": self.label,
            "asset_kind": self.asset_kind,
            "direction": self.direction,
            "cardinality": self.cardinality,
            "required": self.required,
            "binding_config_key": self.binding_config_key,
        }


@dataclass(frozen=True)
class PipelineNodeDefinition:
    key: str
    node_type: str
    category: NodeCategory
    label: str
    description: str
    icon: str
    color: str
    draft_config_schema: dict[str, Any]
    executable_required_config: frozenset[str] = frozenset()
    optional_config: frozenset[str] = frozenset()
    default_config: dict[str, Any] = field(default_factory=dict)
    input_ports: tuple[PipelineNodePort, ...] = ()
    output_ports: tuple[PipelineNodePort, ...] = ()
    emitted_events: tuple[str, ...] = ()
    progress_events: tuple[str, ...] = ()
    run_scopes: tuple[str, ...] = ("full_pipeline", "run_to_node", "start_from_node")
    materialized_asset_kinds: tuple[str, ...] = ()
    runtime_handler: str | None = None
    concrete_type: str | None = None
    # The asset this node executes, as (asset kind, config key naming it).
    # Lineage records ``pipeline -runs-> asset`` for it, so the pipeline nests
    # the step instead of claiming the step's outputs as its own.
    step_asset: tuple[str, str] | None = None

    def __post_init__(self) -> None:
        if self.materialized_asset_kinds:
            object.__setattr__(
                self, "optional_config", self.optional_config | {STEP_OUTPUT_FOLDER_KEY}
            )

    @property
    def allowed_config(self) -> frozenset[str]:
        return self.executable_required_config | self.optional_config

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "node_type": self.node_type,
            "category": self.category,
            "label": self.label,
            "description": self.description,
            "icon": self.icon,
            "color": self.color,
            "draft_config_schema": self.draft_config_schema,
            "executable_required_config": sorted(self.executable_required_config),
            "optional_config": sorted(self.optional_config),
            "default_config": self.default_config,
            "input_ports": [port.to_dict() for port in self.input_ports],
            "output_ports": [port.to_dict() for port in self.output_ports],
            "emitted_events": list(self.emitted_events),
            "progress_events": list(self.progress_events),
            "run_scopes": list(self.run_scopes),
            "materialized_asset_kinds": list(self.materialized_asset_kinds),
            "runtime_handler": self.runtime_handler,
            "concrete_type": self.concrete_type,
        }


__all__ = [
    "STEP_OUTPUT_FOLDER_KEY",
    "NodeCategory",
    "PipelineNodeDefinition",
    "PipelineNodePort",
]
