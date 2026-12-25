"""The node that writes a pipeline's result back onto ontology objects."""

from __future__ import annotations

from backend.models.pipelines import ManagedPipelineNodeType
from backend.modules.managed_pipelines.nodes.constants import (
    NODE_PROGRESS_EVENT,
    PRIMITIVE_ASSET_BUNDLE,
    UPSTREAM_NODE_FIELD_SCHEMA,
)
from backend.modules.managed_pipelines.nodes.types import (
    PipelineNodeDefinition,
    PipelineNodePort,
)
from backend.modules.managed_pipelines.typed_io import UPSTREAM_KEY

MATCH_BY_ENTITY_ID = "entity_id"
MATCH_BY_NAME = "name"
MATCH_BY_PROPERTY = "property"

#: How a step's rows name existing entities; shared by every step that links
#: rows to entities so the modes and their wording cannot drift apart.
ENTITY_MATCH_SCHEMA_PROPERTIES: dict[str, dict[str, object]] = {
    "match_by": {
        "type": "string",
        "enum": [MATCH_BY_ENTITY_ID, MATCH_BY_NAME, MATCH_BY_PROPERTY],
        "default": MATCH_BY_ENTITY_ID,
        "title": "Match entities by",
        "description": (
            "entity_id matches the column against entity ids. name "
            "matches it against canonical names, ignoring case. "
            "property matches it against an indexed text property."
        ),
    },
    "match_property": {
        "type": "string",
        "title": "Identity property",
        "description": (
            "Required when matching by property. The existing indexed "
            "ontology property whose exact value identifies the entity."
        ),
    },
}

PROPERTY_WRITEBACK_NODE_DEFINITIONS: tuple[PipelineNodeDefinition, ...] = (
    PipelineNodeDefinition(
        key="ontology:property_writeback",
        node_type=ManagedPipelineNodeType.PROPERTY_WRITEBACK.value,
        category="operation",
        label="Write entity property",
        description=(
            "Store one column of the incoming rows as a property on existing "
            "entities of one type, matched by entity id, name, or an indexed "
            "ontology property. The typed "
            "value, the map placement, and the graph colouring follow. When "
            "several rows name one entity the last row's value stands; a name "
            "shared by two entities writes nothing and reports the rows as "
            "ambiguous."
        ),
        icon="network",
        color="violet",
        draft_config_schema={
            "type": "object",
            "properties": {
                "entity_type": {
                    "type": "string",
                    "title": "Entity type",
                    "description": "Type of the entities to write onto.",
                },
                "property_name": {
                    "type": "string",
                    "title": "Property",
                    "description": (
                        "Property to write. A property that does not exist yet "
                        "is defined on first use, as a number when every "
                        "incoming value is numeric."
                    ),
                },
                "value_field": {
                    "type": "string",
                    "title": "Value column",
                    "description": (
                        "Column of the incoming rows holding the value to store. "
                        "A dotted path such as properties.score reads into a "
                        "nested object, which is how an ontology query's rows "
                        "carry their properties."
                    ),
                },
                **ENTITY_MATCH_SCHEMA_PROPERTIES,
                "match_field": {
                    "type": "string",
                    "default": MATCH_BY_ENTITY_ID,
                    "title": "Match column",
                    "description": (
                        "Column of the incoming rows holding the entity id, name, "
                        "or property value. Rows that match no entity are reported, "
                        "never created."
                    ),
                },
                UPSTREAM_KEY: UPSTREAM_NODE_FIELD_SCHEMA,
            },
        },
        executable_required_config=frozenset({"entity_type", "property_name", "value_field"}),
        optional_config=frozenset(
            {"match_by", "match_field", "match_property", UPSTREAM_KEY}
        ),
        default_config={"match_by": MATCH_BY_ENTITY_ID, "match_field": MATCH_BY_ENTITY_ID},
        input_ports=(
            PipelineNodePort(
                key="rows",
                label="Rows",
                asset_kind=PRIMITIVE_ASSET_BUNDLE,
                direction="input",
                cardinality="many",
                required=False,
            ),
        ),
        output_ports=(
            PipelineNodePort(
                key="rows",
                label="Written rows",
                asset_kind=PRIMITIVE_ASSET_BUNDLE,
                direction="output",
                cardinality="many",
            ),
        ),
        emitted_events=("ontology.property_writeback",),
        progress_events=(NODE_PROGRESS_EVENT,),
        runtime_handler="property_writeback",
    ),
)
