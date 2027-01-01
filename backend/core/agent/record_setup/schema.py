"""What the model reads about ``load_records``."""

from __future__ import annotations

from typing import Any

PROPERTY_TYPE_NAMES = ["string", "number", "boolean", "date", "url", "enum", "geometry", "json"]

#: Settings of a record type passed straight to the type definition.
TYPE_SETTINGS = (
    "description",
    "stratum",
    "operational_config",
    "color",
    "geo_binding",
    "geo_track_binding",
    "time_binding",
    "type_aliases",
    "parent_type",
    "summary_card",
    "avatar_property",
)

DESCRIPTION = (
    "Turn files and tables into linked project records in one call: the record types, their "
    "links, how each table's rows become records, and the load itself. Describe the whole model "
    "at once. Lodge checks all of it first and returns every problem together, saving nothing "
    "until the plan is right; then it loads the types in the right order, waits, and returns "
    "the record and link counts. Use it whenever someone wants an app, a dashboard or answers "
    "over a file or table that is not records yet. It reads an attached CSV or spreadsheet "
    "directly, so there is nothing to convert, import, profile or define first; look at the "
    "rows, then call this. Give every real thing its own type, even when the data only names "
    "it in a column: an order list with a supplier column is an order type and a supplier type, "
    "both loaded from the same table and linked. Never make a type that is only a time period. "
    "Calling it again with a changed plan updates the same types and loads. For rows that need "
    "cleaning first, write the clean table with run_python deliver_table and load from that."
)

_FIELD = {
    "type": "object",
    "properties": {
        "column": {"type": "string", "description": "Column in the file or table."},
        "name": {
            "type": "string",
            "description": "snake_case field name on the record. Defaults to the column's name.",
        },
        "type": {
            "type": "string",
            "enum": PROPERTY_TYPE_NAMES,
            "description": (
                "Defaults to the column's stored type. Say date for dates, which files hold "
                "as text."
            ),
        },
        "enum_values": {"type": "array", "items": {"type": "string"}},
        "description": {"type": "string"},
        "history_by": {
            "type": "string",
            "description": (
                "Only when several rows describe the same record on different dates and this "
                "column is one of the things that changed: the column holding each row's date. "
                "Every value is kept with its date, and the record shows the latest."
            ),
        },
        "keep_last_row": {
            "type": "boolean",
            "description": (
                "Rows with the same key normally have to agree on a field. True accepts the "
                "last row's value where they differ; only when the difference does not matter."
            ),
        },
    },
    "required": ["column"],
}

_LINK = {
    "type": "object",
    "properties": {
        "to": {"type": "string", "description": "Name of the record type it points to."},
        "columns": {
            "type": "array",
            "items": {"type": "string"},
            "description": (
                "Columns in this record's own table that hold the other record's key, in the "
                "order of that key."
            ),
        },
        "name": {
            "type": "string",
            "description": "snake_case name of the link. Defaults to <this type>_<other type>.",
        },
        "display_name": {"type": "string"},
        "cardinality": {
            "type": "string",
            "enum": ["many_to_one", "one_to_one", "many_to_many", "one_to_many"],
            "description": "Defaults to many_to_one: many of these records share one of those.",
        },
        "distinct": {
            "type": "boolean",
            "description": (
                "True when another kind of link already joins these two types and this one "
                "means something different."
            ),
        },
        "mapping_options": {
            "type": "object",
            "description": (
                "Extra relationship_mappings keys, such as valid_from_column and "
                "valid_to_column, or a join table."
            ),
        },
    },
    "required": ["to", "columns"],
}

_RECORD_TYPE = {
    "type": "object",
    "properties": {
        "name": {"type": "string", "description": "snake_case name, singular: weigh_in."},
        "display_name": {"type": "string", "description": "What people read: Weigh-in."},
        "icon": {"type": "string", "description": "Lucide icon name, such as scale or truck."},
        "from": {
            "type": "string",
            "description": (
                "The file or table its rows come from: the name or id of a file in the project "
                "or chat, or the name or id of a table. For one sheet of a workbook, "
                "'book.xlsx - Sheet name'."
            ),
        },
        "key": {
            "type": "array",
            "items": {"type": "string"},
            "description": (
                "Columns that together say which record a row is about. Rows with the same key "
                "become one record."
            ),
        },
        "title": {
            "type": "string",
            "description": (
                "What the record is called: a column, or a pattern of columns such as "
                "'{ear_tag} · {date}'."
            ),
        },
        "fields": {
            "type": "array",
            "items": _FIELD,
            "description": (
                "The columns that describe this record itself. Omit to keep every column. For a "
                "type drawn out of another record's table, list only its own columns."
            ),
        },
        "links": {"type": "array", "items": _LINK},
        "more_properties": {
            "type": "array",
            "items": {"type": "object"},
            "description": (
                "Fields the data does not hold but an app or action will fill in, as "
                "{name, type, temporal, description?, enum_values?}. temporal is true when the "
                "value can differ for the same record on two dates."
            ),
        },
        "same_across_tables": {
            "type": "boolean",
            "description": (
                "True when the key identifies the same real thing in every table that loads "
                "this type, so rows from two tables become one record."
            ),
        },
        "description": {"type": "string"},
        "stratum": {
            "type": "string",
            "enum": ["world", "operational"],
            "description": (
                "operational for things people work through steps, such as orders or tasks, "
                "which actions can then change; it needs operational_config. Defaults to world."
            ),
        },
        "operational_config": {
            "type": "object",
            "description": (
                "For operational types: {enabled: true, initial_state: 'open', states: "
                "[{name: 'open', display_name: 'Open'}, {name: 'done', display_name: 'Done', "
                "terminal: true}]}."
            ),
        },
        "color": {"type": "string"},
        "avatar_property": {"type": "string"},
        "geo_binding": {
            "type": "object",
            "description": (
                "Puts the records on the map: {kind: 'lat_lon', lat_property, lon_property} "
                "naming two number fields, or {kind: 'wkt' | 'geojson', geometry_property}."
            ),
        },
        "mapping_options": {
            "type": "object",
            "description": (
                "Extra mapping_config keys of control_ontology_workspace create_table_mapping, "
                "such as row_filter."
            ),
        },
    },
    "required": ["name", "display_name", "icon", "from", "key", "title"],
}

LOAD_RECORDS_SCHEMA: dict[str, Any] = {
    "description": DESCRIPTION,
    "parameters": {
        "type": "object",
        "properties": {
            "record_types": {
                "type": "array",
                "minItems": 1,
                "items": _RECORD_TYPE,
                "description": (
                    "Every type to load, in any order. A type fed by two tables appears twice, "
                    "once for each."
                ),
            },
        },
        "required": ["record_types"],
    },
}

RECORD_TYPE_KEYS = frozenset(_RECORD_TYPE["properties"]) | frozenset(TYPE_SETTINGS)
FIELD_KEYS = frozenset(_FIELD["properties"])
LINK_KEYS = frozenset(_LINK["properties"])
