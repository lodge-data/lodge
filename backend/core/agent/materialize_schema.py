"""Input schema for the ``materialize_ontology_records`` agent tool."""

from __future__ import annotations

from typing import Any

MATERIALIZE_SCHEMA: dict[str, Any] = {
    "name": "materialize_ontology_records",
    "description": (
        "Create ontology entities and relationships from vetted records, "
        "under governance. For uploaded DataTables, inspect and reuse existing "
        "control_ontology_workspace list_table_mappings/materialize_table_mapping "
        "contracts instead; do not copy mapped rows into this tool or create "
        "parallel types to bypass an existing mapping. Use this to persist "
        "vetted records without a source-table mapping, such as researched facts "
        "(e.g. parishes and their staff) into the knowledge graph: it "
        "creates each entity through identity resolution (deduping against "
        "existing entities) and returns the resolved entity_id for each, "
        "so you never invent IDs. Reference relationship endpoints by the "
        "name+type you pass in this same call (or an existing entity's "
        "name+type). Entity types and relationship types must already exist "
        "in the project. Does not send anything or change operational state."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "entities": {
                "type": "array",
                "description": "Entities to create/resolve.",
                "items": {
                    "type": "object",
                    "required": ["type", "name"],
                    "properties": {
                        "type": {
                            "type": "string",
                            "description": "Entity type (e.g. parish, person).",
                        },
                        "name": {"type": "string", "description": "Canonical name."},
                        "properties": {
                            "type": "object",
                            "description": (
                                "Property key/values, checked against the declared "
                                "property types (unambiguous values are normalized, "
                                "others refused). A property marked temporal on "
                                "the type takes dated values: {value, valid_from, "
                                "valid_to?} or a list of them; a flat value is "
                                "refused. Never invent dates. A link to another "
                                "record goes in relationships, not here."
                            ),
                        },
                    },
                },
            },
            "relationships": {
                "type": "array",
                "description": "Relationships between the entities (by name+type).",
                "items": {
                    "type": "object",
                    "required": ["from_name", "from_type", "to_name", "to_type", "type"],
                    "properties": {
                        "from_name": {"type": "string"},
                        "from_type": {"type": "string"},
                        "to_name": {"type": "string"},
                        "to_type": {"type": "string"},
                        "type": {
                            "type": "string",
                            "description": "Relationship type (e.g. employed_by).",
                        },
                        "properties": {"type": "object"},
                        "valid_from": {
                            "type": "string",
                            "description": "ISO date/datetime or four-digit year.",
                        },
                        "valid_to": {
                            "type": "string",
                            "description": "ISO date/datetime or four-digit year.",
                        },
                        "distinct_valid_from": {
                            "type": "boolean",
                            "description": (
                                "Use true when repeated intervals for the same pair are "
                                "separate relationship facts. Requires valid_from."
                            ),
                        },
                    },
                },
            },
        },
        "required": ["entities"],
    },
}
