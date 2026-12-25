"""Model-facing schema for the ``query_ontology`` agent tool."""

from backend.core.agent.ontology_project_argument import PROJECT_ID_PROPERTY

QUERY_ONTOLOGY_SCHEMA: dict = {
    "name": "query_ontology",
    "description": (
        "Query the project's entity records: ingested documents and connected "
        "business systems alike, with their properties and relationships. "
        "Includes operational records (cases, tasks, requests, decisions, "
        "assumptions, and similar process objects), which are the system of "
        "record for their own current status; read that status here rather "
        "than from an uploaded table that models the same objects. "
        "Entity types are project-specific; an empty result lists the types "
        "you can query."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "project_id": PROJECT_ID_PROPERTY,
            "list_readable_projects": {
                "type": "boolean",
                "description": (
                    "Return every project you can read with its entity types, live "
                    "counts and relationship types, instead of entities. Use it to find "
                    "the project_id of data that lives in another project."
                ),
            },
            "entity_ids": {
                "type": "array",
                "maxItems": 50,
                "items": {"type": "string", "format": "uuid"},
                "description": (
                    "Read these entities by id instead of searching. Each requested id "
                    "gets one entry in refs: live, redirect (merged into the survivor "
                    "whose record is returned), tombstone (deleted, with the reason and "
                    "any successor) or not_found. Use the id's owning project_id."
                ),
            },
            "entity_type": {
                "type": "string",
                "description": (
                    "Exact entity type name from this project, such as "
                    "account or program_commitment. Omit to read every type. "
                    "list_filterable_properties=true returns the types with "
                    "counts."
                ),
            },
            "name_query": {
                "type": "string",
                "description": (
                    "Case-insensitive substring of the entity's display name. "
                    "It does not search property values or source systems; use "
                    "property_filters for those."
                ),
            },
            "limit": {
                "type": "integer",
                "description": "Max entities to return (default 20)",
            },
            "offset": {
                "type": "integer",
                "minimum": 0,
                "description": "Entities to skip when continuing a prior result.",
            },
            "include_relationships": {
                "type": "boolean",
                "description": "Include relationships for each entity (default false)",
            },
            "as_of": {
                "type": "string",
                "description": (
                    "Filter relationships to those valid at this instant: ISO "
                    "date, ISO datetime, or a bare 4-digit year (interpreted "
                    "mid-year). Relationships without valid_from/valid_to are "
                    "timeless and always included. A bare year probes one instant "
                    "mid-year, so it matches year-granular intervals; date-precise "
                    "intervals need a date-precise as_of. Omit for the full graph."
                ),
            },
            "relationship_limit": {
                "type": "integer",
                "description": (
                    "Max relationships to return per entity when include_relationships "
                    "is true (default 10, max 50)."
                ),
            },
            "include_timeseries": {
                "type": "boolean",
                "description": (
                    "List each entity's time-series properties (name, "
                    "value_type, backing columns). Series values live in the "
                    "backing table, not entity.properties; read them with "
                    "timeseries_property."
                ),
            },
            "timeseries_property": {
                "type": "string",
                "description": (
                    "Read this time-series property's values for the matched "
                    "entities (first 5). Optional timeseries_start / "
                    "timeseries_end (ISO) and timeseries_granularity "
                    "(raw|minute|hour|day|month|year) bound and bucket the "
                    "read; defaults cover the full permitted span for the "
                    "granularity. Season-style bare-year timestamp columns "
                    "are supported."
                ),
            },
            "timeseries_start": {"type": "string"},
            "timeseries_end": {"type": "string"},
            "timeseries_granularity": {
                "type": "string",
                "enum": ["raw", "minute", "hour", "day", "month", "year"],
            },
            "include_operations": {
                "type": "boolean",
                "description": (
                    "Include the governed operations each returned record accepts "
                    "in its current state (default false): the changes that can be "
                    "proposed for review with propose_ontology_operation."
                ),
            },
            "property_filters": {
                "type": "array",
                "items": {"type": "string"},
                "description": (
                    "Typed property predicates, ANDed. Format per item: "
                    "'key:op:value' with op in eq|neq|contains|in|gt|gte|lt|lte|"
                    "between|exists. Examples: 'state:eq:WI', "
                    "'founded_year:between:1850:1900', 'city:in:Madison,La Crosse', "
                    "'phone:exists'. Call with list_filterable_properties=true "
                    "first to discover available keys and values."
                ),
            },
            "list_filterable_properties": {
                "type": "boolean",
                "description": (
                    "Return the entity types you can query and the project's "
                    "filterable property keys with their types and top observed "
                    "values instead of entities. Use this to discover valid "
                    "entity_type values and what property_filters can express."
                ),
            },
        },
    },
}

__all__ = ["QUERY_ONTOLOGY_SCHEMA"]
