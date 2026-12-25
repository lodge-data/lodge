"""Operation-graph managed-pipeline node definitions."""

from __future__ import annotations

from backend.models.knowledge.ontology_operations import OPERATION_RUN_STATUSES
from backend.models.pipelines import ManagedPipelineNodeType
from backend.modules.managed_pipelines.nodes.constants import (
    NODE_PROGRESS_EVENT,
    PRIMITIVE_ASSET_BUNDLE,
)
from backend.modules.managed_pipelines.nodes.types import (
    PipelineNodeDefinition,
    PipelineNodePort,
)
from backend.modules.managed_pipelines.ontology_query_filters import (
    ONTOLOGY_QUERY_DEFAULT_LIMIT,
    ONTOLOGY_QUERY_MAX_LIMIT,
)

OPERATION_GRAPH_NODE_DEFINITIONS: tuple[PipelineNodeDefinition, ...] = (
    PipelineNodeDefinition(
        key="ontology:query",
        node_type=ManagedPipelineNodeType.ONTOLOGY_QUERY.value,
        category="operation",
        label="Find records",
        description="Select objects or actions for later steps.",
        icon="network",
        color="emerald",
        draft_config_schema={
            "type": "object",
            "properties": {
                "record_kind": {
                    "type": "string",
                    "title": "Records",
                    "enum": ["objects", "actions"],
                    "default": "objects",
                },
                "action_type_id": {
                    "type": "string",
                    "title": "Action type",
                    "x-lodge-picker": "operation_type",
                    "x-lodge-visible-when": {"record_kind": ["actions"]},
                    "description": "Limit action history to this action type.",
                },
                "action_status": {
                    "type": "string",
                    "title": "Action status",
                    "x-lodge-visible-when": {"record_kind": ["actions"]},
                    "enum": list(OPERATION_RUN_STATUSES),
                },
                "created_from": {
                    "type": "string",
                    "title": "Created from",
                    "description": "Include this time. Example: 2026-11-01T00:00:00Z.",
                    "x-lodge-visible-when": {"record_kind": ["actions"]},
                },
                "created_before": {
                    "type": "string",
                    "title": "Created before",
                    "description": "Exclude this time. Example: 2026-12-01T00:00:00Z.",
                    "x-lodge-visible-when": {"record_kind": ["actions"]},
                },
                # x-lodge-picker drives the guided inspector controls: the
                # frontend resolves each picker to live project vocabulary
                # (entity types, relationship types, typed property
                # definitions) instead of free-text fields.
                "entity_types": {
                    "x-lodge-visible-when": {"record_kind": ["objects"]},
                    "type": "array",
                    "items": {"type": "string"},
                    "title": "Entity types",
                    "x-lodge-picker": "entity_types",
                    "description": "Match any of the selected types; empty means every type.",
                },
                "name_query": {
                    "x-lodge-visible-when": {"record_kind": ["objects"]},
                    "type": "string",
                    "title": "Name contains",
                    "description": "Case-insensitive match on entity names.",
                },
                "identity_filter": {
                    "x-lodge-visible-when": {"record_kind": ["objects"]},
                    "type": "object",
                    "title": "Source identity",
                    "properties": {
                        "field": {"type": "string", "minLength": 1},
                        "value": {"type": "string", "minLength": 1},
                    },
                    "required": ["field", "value"],
                    "additionalProperties": False,
                    "description": (
                        "Exact match on a source identity field, such as truck_key or shipment_key."
                    ),
                },
                "property_filters": {
                    "x-lodge-visible-when": {"record_kind": ["objects"]},
                    "type": "array",
                    # Each item is either one condition (string) or an OR-group
                    # of conditions (array of strings); items are ANDed.
                    "items": {},
                    "title": "Property filters",
                    "x-lodge-picker": "property_filters",
                    "description": (
                        "Conditions on the selected objects' properties. "
                        "Rows joined with AND must all match; rows joined "
                        "with OR match if any of them does."
                    ),
                },
                "object_state": {
                    "x-lodge-visible-when": {"record_kind": ["objects"]},
                    "type": "object",
                    "title": "State",
                    "x-lodge-picker": "object_state",
                    "properties": {
                        "op": {
                            "type": "string",
                            "enum": ["is", "is_not", "has_none", "has_any"],
                        },
                        "values": {"type": "array", "items": {"type": "string"}},
                    },
                    "description": (
                        "Filter by the states declared on the operational "
                        "object - the same states its actions move it through."
                    ),
                },
                "linked_to": {
                    "x-lodge-visible-when": {"record_kind": ["objects"]},
                    "type": "object",
                    "title": "Linked to",
                    "x-lodge-picker": "linked_to",
                    "properties": {
                        "relationship_type": {"type": "string"},
                        "target_entity_type": {"type": "string"},
                        "target_entity_id": {
                            "type": "string",
                            "format": "uuid",
                            "description": "Only objects linked to this exact object.",
                        },
                        "direction": {
                            "type": "string",
                            "enum": ["either", "outgoing", "incoming"],
                            "default": "either",
                        },
                        "target_object_state": {
                            "type": "object",
                            "properties": {
                                "op": {
                                    "type": "string",
                                    "enum": ["is", "is_not", "has_none", "has_any"],
                                },
                                "values": {"type": "array", "items": {"type": "string"}},
                            },
                        },
                    },
                    "description": (
                        "Only keep objects connected to another object - "
                        "for example, people linked to an organization. "
                        "Optionally require the linked object to be in a "
                        "given state (for example, loads on a route whose "
                        "state is uncovered)."
                    ),
                },
                "limit": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": ONTOLOGY_QUERY_MAX_LIMIT,
                    "default": ONTOLOGY_QUERY_DEFAULT_LIMIT,
                    "description": (
                        "Most records this step may find. If more records match, "
                        "the step fails instead of dropping some: raise this or "
                        "narrow the filters."
                    ),
                },
                "include_operations": {
                    "type": "boolean",
                    "default": True,
                    "x-lodge-visible-when": {"record_kind": ["objects"]},
                },
            },
        },
        optional_config=frozenset(
            {
                "entity_type",
                "record_kind",
                "action_type_id",
                "action_status",
                "created_from",
                "created_before",
                "entity_types",
                "object_state",
                "name_query",
                "identity_filter",
                "property_filters",
                "linked_to",
                "limit",
                "include_operations",
            }
        ),
        output_ports=(
            PipelineNodePort(
                key="entities",
                label="Records",
                asset_kind=PRIMITIVE_ASSET_BUNDLE,
                direction="output",
                cardinality="many",
            ),
        ),
        emitted_events=("ontology.query",),
        progress_events=(NODE_PROGRESS_EVENT,),
        runtime_handler="ontology_query",
    ),
)

__all__ = ["OPERATION_GRAPH_NODE_DEFINITIONS"]
