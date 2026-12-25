"""JSON schemas for Automation Builder connector/analytics/ontology/writeback nodes."""

from __future__ import annotations

from backend.core.agent.workflow_automation.tool_schema_helpers import (
    _dependencies_schema,
)


def _connector_nodes_schema() -> dict:
    return {
        "type": "array",
        "description": (
            "First-party managed-pipeline connector_sync node specs for all external "
            "ingestion. Reference available_connectors from query_workflow_automation "
            "via config.connector_id. Inspect each connector's features.trigger_modes "
            "and supports_streaming before reusing it. If no matching connector config exists but "
            "available_connector_types contains the source type, call "
            "action=create_connector first and use the returned connector id. A "
            "connector with execution_capabilities.structured_extraction."
            "recommended_execution='agent_task' must not be used here; author a "
            "build-mode agent_nodes step using firecrawl_extract instead. A "
            "connector still in configuration_required state is accepted here and "
            "wired as a normal node; the connector carries the not-ready state and "
            "the run is gated until the operator configures it, so do not block on it. "
            "For live feeds, use stream-capable connector types and add stream "
            "triggers. Live plant or machine data (MQTT, Sparkplug B, MES events, a "
            "gateway posting over HTTPS) is always a machine_telemetry connector, "
            "never a separate intake source: create it with action=create_connector "
            "(config.transport https_push or mqtt, config.mapping from "
            "GET /api/machine-intake/default-mapping or omitted for the default "
            "profile). Creating it also creates its live pipeline: this connector "
            "node, a datatable_materialization node with config.mode='apply_mapping' "
            "(shown as Map into ontology) and a stream trigger. Its outputs are one "
            "typed DataTable per mapping stream. To transform a stream, add a SQL "
            "transform_run node after the connector node and make Map into ontology "
            "depend on it; on a live run it reads only new rows of its first input "
            "and appends, and the edit takes effect at the next window. A mapping on "
            "the transform output must copy the stream mapping's identity_resolution "
            "so derived columns land on the stream's entities. For a broad recurring "
            "collection, this connector is the scheduled source boundary after "
            "one-time discovery; do not replace it with an agent node that polls and "
            "enriches the entire collection."
        ),
        "items": {
            "type": "object",
            "properties": {
                "node_key": {"type": "string"},
                "node_type": {
                    "type": "string",
                    "enum": ["connector_sync"],
                },
                "display_name": {"type": "string"},
                "config": {
                    "type": "object",
                    "description": (
                        "Must include connector_id for an existing available_connectors "
                        "entry. Include only connector settings the prewritten connector supports."
                    ),
                },
                "dependencies": _dependencies_schema(
                    "Optional connector node dependencies as node keys or dependency objects."
                ),
            },
            "required": ["node_key", "node_type", "config"],
        },
    }


def _analytics_nodes_schema() -> dict:
    return {
        "type": "array",
        "description": (
            "First-party analytics node specs for deterministic high-volume stream "
            "or event analysis. Use stream_analytics for live/event/tick/telemetry "
            "surveillance instead of writing custom function code for rolling "
            "z-score, drift, volatility, or drawdown detection. Connect it to "
            "connector_nodes, functions, agent_nodes, or static datatable inputs. "
            "If the operator asks for anomalies, flags, volatility, drawdown, stale "
            "feeds, duplicate rows, sudden jumps, quiet periods, or review tables, "
            "include deterministic analytics_nodes or functions that emit tables; "
            "do not use an agent node as the only analysis step."
        ),
        "items": {
            "type": "object",
            "properties": {
                "node_key": {"type": "string"},
                "node_type": {
                    "type": "string",
                    "enum": ["stream_analytics"],
                },
                "display_name": {"type": "string"},
                "config": {
                    "type": "object",
                    "description": (
                        "Stream analytics config. Typical fields: entity_column "
                        "(symbol/account/category), time_column (observed_at/timestamp), "
                        "value_column (price/amount/score), window_size, "
                        "z-score threshold, drift_threshold, progress_every_rows, "
                        "and optional static_input_assets."
                    ),
                },
                "dependencies": _dependencies_schema(
                    "Optional analytics dependencies as node keys, function keys, "
                    "or dependency objects."
                ),
            },
            "required": ["node_key", "node_type"],
        },
    }


def _ontology_nodes_schema() -> dict:
    return {
        "type": "array",
        "description": (
            "First-party ontology/enrichment node specs for governed operations "
            "on ontology objects. WIRING: declare dependencies explicitly. "
            "Do not rely on list order, canvas position, or topological tie-breaks "
            "to sequence actions. config.upstream_node_key is only the data "
            "source; dependencies are the run-order gates, and must include "
            "the upstream data source plus every prior branch that must finish "
            "first. To MODIFY an existing canvas step reuse its exact "
            "node_key (updates merge with the canvas; fresh keys for the same "
            "role create parallel duplicates). Node types: ontology_query selects ontology "
            "objects by type, name, property, state, and link filters; "
            "geocode adds coordinates to incoming rows and supports either "
            "config.address_field or a config.query_template such as "
            "'{site_name} {city}' when the provider needs multiple clues; web_enrich adds web "
            "search results per row (config.query_template required); "
            "property_writeback writes one column of the incoming rows onto a "
            "property of existing entities of one type, matched by entity id, "
            "name, or indexed property (config.entity_type, config.property_name, "
            "config.value_field; config.match_by 'entity_id' or 'name', "
            "or 'property'; config.match_field the matching column and "
            "config.match_property the identity property when that mode is used), "
            "and is how a derived "
            "score lands on the entities a map or table then reads; "
            "video_annotations places one marker per incoming row on a video's "
            "timeline (config.video_id, often a $trigger binding; config.label, "
            "where {column} inserts a value; config.start_field the time in "
            "seconds, or a list of times for one marker each; optional "
            "config.end_field, config.note, and config.entity_type plus the "
            "match settings above to link each marker to its entity). Each run "
            "replaces the markers that step placed and keeps everyone else's. "
            "Optional config.corrected_start_property, config.corrected_end_property "
            "and, for a list time column, config.corrected_times_property name the "
            "linked entity's properties that a person's edit of a placed marker "
            "writes back to, as that person, so reviewed timings reach the record. "
            "A pipeline lands and shapes data; it does not act on operational "
            "objects. To propose or execute a governed operation, author an "
            "operational RULE in the Operations workspace instead: rules fire "
            "per object, so one object waiting on approval never blocks "
            "another, and a pipeline never parks waiting for a person. "
            "Each node's rows flow from the "
            "node named by config.upstream_node_key; when a node lists exactly "
            "one dependency, Lodge wires that dependency as the upstream "
            "automatically."
        ),
        "items": {
            "type": "object",
            "properties": {
                "node_key": {"type": "string"},
                "node_type": {
                    "type": "string",
                    "enum": [
                        "geocode",
                        "ontology_query",
                        "property_writeback",
                        "video_annotations",
                        "web_enrich",
                    ],
                },
                "display_name": {"type": "string"},
                "enabled": {"type": "boolean"},
                "config": {
                    "type": "object",
                    "description": (
                        "Settings for the prewritten node type; only its "
                        "declared config keys are accepted, with these exact "
                        "shapes. ontology_query: entity_types (array of type "
                        "names), name_query (string), property_filters (array "
                        "of 'key:op:value' strings; ops eq, neq, contains, "
                        "not_contains, in, not_in, exists, not_exists, gt, "
                        "gte, lt, lte, between; nest an array of strings for "
                        "an OR group), object_state (OBJECT, never a string: "
                        '{"op": "is"|"is_not"|"has_none"|'
                        '"has_any", "values": [state names]}; values '
                        "required only for is/is_not), linked_to (OBJECT: "
                        '{"relationship_type"?, "target_entity_type"?, '
                        '"direction": "either"|"outgoing"|'
                        '"incoming"}), limit (integer). '
                    ),
                },
                "dependencies": _dependencies_schema(
                    "Required for row-consuming ontology/action nodes unless "
                    "a static target/run id is configured. Items are node keys, "
                    "function keys, or dependency objects. Include the data "
                    "source and every wait-for prerequisite. A single dependency "
                    "is also wired as config.upstream_node_key for row-consuming "
                    "node types."
                ),
            },
            "required": ["node_key", "node_type"],
        },
    }


def _writeback_nodes_schema() -> dict:
    return {
        "type": "array",
        "description": (
            "First-party managed-pipeline writeback node specs for outputs sent to "
            "external systems. Do not implement external delivery in function "
            "source code. Function-generated DataTables and files should be "
            "returned directly in the function manifest; the runtime materializes "
            "them as Lodge assets without a separate writeback node. Use writeback "
            "nodes for notification, webhook, or external delivery after "
            "a connector, function, or agent node. If the operator requested a "
            "delivery destination but no alert channel/webhook is configured yet, "
            "create a disabled writeback node with a clear display_name and "
            "upstream_node_key instead of blocking workflow generation. Do not add "
            "notification/webhook nodes for visual review tables, anomaly tables, "
            "dashboard tables, or spreadsheet-style outputs unless the operator "
            "explicitly asks to send, email, notify, post, or call a webhook."
        ),
        "items": {
            "type": "object",
            "properties": {
                "node_key": {"type": "string"},
                "node_type": {
                    "type": "string",
                    "enum": [
                        "datatable_materialization",
                        "external_webhook",
                        "connector_write",
                        "notification",
                    ],
                },
                "display_name": {"type": "string"},
                "enabled": {
                    "type": "boolean",
                    "description": (
                        "Set false when the node is intentionally present but "
                        "waiting for operator configuration such as an alert "
                        "channel or webhook destination."
                    ),
                },
                "config": {
                    "type": "object",
                    "description": (
                        "Settings for the prewritten writeback/output node. "
                        "Do not place generated source code here. "
                        "A datatable_materialization node with mode='apply_mapping' is "
                        "Map into ontology: it applies each upstream table's ontology "
                        "mapping to the rows that arrived since it last ran (new records, "
                        "dated time series, states, relationships); optional "
                        "datatable_ids limits it to some upstream tables. "
                        "Do not add file-type-specific nodes just to produce "
                        "documents; use function outputs or agent node outputs "
                        "for generated files. Notification nodes should normally "
                        "set upstream_node_key to the document-producing node; "
                        "use destination='in_app' for Lodge inbox alerts, or "
                        "provide channel_id/delivery_destination for external delivery. "
                        "For Slack, set destination='slack', connector_id to the project's "
                        "Slack connection, delivery_destination to a channel ID (C...), "
                        "Slack user ID, or email, and optional copy_recipients to people "
                        "to @mention. "
                        "A connector_write node creates or updates one record in a "
                        "connected app: set connector_type and connector_id to an active "
                        "project connection whose connector type lists write_record_types, "
                        "record_type and operation to one of those record types and its "
                        "operations, record_key to a stable source identifier, and either "
                        "upstream_node_key to a step producing exactly one record or an "
                        "explicit record object in the provider's own field names. Writes "
                        "wait for review unless review_required is false."
                    ),
                },
                "dependencies": _dependencies_schema(
                    "Optional writeback dependencies as node keys, function keys, "
                    "or dependency objects."
                ),
            },
            "required": ["node_key", "node_type"],
        },
    }
