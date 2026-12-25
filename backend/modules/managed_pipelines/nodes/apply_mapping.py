"""The "Map into ontology" pipeline step definition."""

from __future__ import annotations

from backend.models.pipelines import ManagedPipelineNodeType
from backend.modules.assets import AssetKind
from backend.modules.managed_pipelines.nodes.constants import (
    NODE_PROGRESS_EVENT,
    UUID_FIELD_SCHEMA,
)
from backend.modules.managed_pipelines.nodes.types import (
    PipelineNodeDefinition,
    PipelineNodePort,
)

APPLY_MAPPING_NODE = PipelineNodeDefinition(
    key="ontology:apply_mapping",
    node_type=ManagedPipelineNodeType.DATATABLE_MATERIALIZATION.value,
    category="output",
    label="Map into ontology",
    description=(
        "Apply each upstream table's ontology mapping to the rows that arrived since "
        "the last run: new records, dated time-series values, states and relationships."
    ),
    icon="graph",
    color="cyan",
    draft_config_schema={
        "type": "object",
        "properties": {
            "require_resolved_relationships": {
                "type": "boolean",
                "title": "Require all relationship targets",
                "description": (
                    "Stop if an input is missing or unmapped, a row fails, or a relationship "
                    "target is missing."
                ),
            },
            "datatable_ids": {
                "type": "array",
                "items": UUID_FIELD_SCHEMA,
                "title": "Tables",
                "x-lodge-picker": "datatables",
                "description": (
                    "Only these upstream tables. Leave empty to map every upstream "
                    "table that has an ontology mapping."
                ),
            },
        },
    },
    optional_config=frozenset(
        {"mode", "datatable_ids", "require_resolved_relationships", "identity_guard"}
    ),
    default_config={"mode": "apply_mapping"},
    input_ports=(
        PipelineNodePort(
            key="source",
            label="Tables",
            asset_kind=AssetKind.DATATABLE.value,
            direction="input",
            cardinality="many",
        ),
    ),
    output_ports=(
        PipelineNodePort(
            key="table",
            label="Mapped tables",
            asset_kind=AssetKind.DATATABLE.value,
            direction="output",
            cardinality="many",
            required=False,
        ),
    ),
    progress_events=(NODE_PROGRESS_EVENT,),
    runtime_handler="datatable_materialization",
    concrete_type="apply_mapping",
)


__all__ = ["APPLY_MAPPING_NODE"]
