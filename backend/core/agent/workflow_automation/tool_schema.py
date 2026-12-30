"""JSON schemas for Automation Builder agent tools.

This module is the public entry point (``query_workflow_automation_schema``,
``control_workflow_automation_schema``) plus a re-export surface: the schema
fragments for individual node/operation domains live in the sibling
``tool_schema_*`` submodules.
"""

from __future__ import annotations

from backend.core.agent.workflow_automation.tool_schema_agent_nodes import (
    _agent_nodes_schema,
)
from backend.core.agent.workflow_automation.tool_schema_functions import (
    _functions_schema,
)
from backend.core.agent.workflow_automation.tool_schema_pipeline_nodes import (
    _analytics_nodes_schema,
    _connector_nodes_schema,
    _ontology_nodes_schema,
    _writeback_nodes_schema,
)
from backend.core.agent.workflow_automation.tool_schema_run_inputs import (
    _trigger_run_properties,
)

__all__ = [
    "query_workflow_automation_schema",
    "control_workflow_automation_schema",
]


def query_workflow_automation_schema(name: str) -> dict:
    return {
        "name": name,
        "description": (
            "Inspect pipelines, including nodes, triggers, "
            "generated function source, package requests, graph warnings, "
            "recent runs, available connector configs/types (pass "
            "connector_type for one type's full schema), "
            "and chat-uploaded context assets. Call this before mutating an "
            "Pipeline workflow."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "definition_id": {
                    "type": "string",
                    "description": "Workflow UUID. Defaults to the active pipeline workspace.",
                },
                "limit": {
                    "type": "integer",
                    "description": "List limit when definition_id is omitted.",
                },
                "include_source": {
                    "type": "boolean",
                    "description": "Include generated function source code. Defaults true.",
                },
                "connector_type": {
                    "type": "string",
                    "description": (
                        "Return the full config and credentials JSON Schemas for "
                        "this one connector type (accepts aliases, e.g. 'http' or "
                        "'rest' for http_dataset). available_connector_types always "
                        "lists every registered type in short form; an absent flag is "
                        "false and absent output_kinds means tables only. supports_oauth: "
                        "a person signs in from the setup UI. needs_credentials: a person "
                        "supplies a secret, and only this lookup returns the field names. "
                        "Set this before create_connector instead of guessing fields."
                    ),
                },
            },
        },
    }


def control_workflow_automation_schema(name: str) -> dict:
    return {
        "name": name,
        "description": (
            "Mutate the active pipeline through strict "
            "pipeline and function interfaces. Default complex/stateful "
            "work to durable ontology objects and governed operation transitions; "
            "first-party row enrichment includes geocode for turning address "
            "columns into source-backed coordinates and web_enrich for web results. "
            "agent tasks provide bounded research or judgment, not the system of "
            "record. For recurring or broad source collections, discover source "
            "families once and build a connector/parser/materialization pipeline; "
            "do not use one scheduled agent node as the crawl and enrichment loop. "
            "Use a lightweight agent-only chain only when the operator "
            "explicitly requests that exception. For narrow repairs to "
            "an existing step's config, dependencies, enabled state, position, "
            "or display name, use action=patch_node instead of generate_workflow."
            " For a source-only repair to an existing function, use "
            "action=update_function_source; it preserves workflow nodes and does "
            "not start a verification run."
            " Any step can be mocked in a test scenario with a node_fixtures "
            "entry, exactly like a mock object in a unit test: the step is not "
            "executed, the entry's rows become its output, and the rest of the "
            "chain runs for real against them. Nothing is persisted. Mock every "
            "step whose real execution the test cannot or should not rely on -- "
            "agent_run (slow and costs money), ontology_query and other steps "
            "that read stored data the test has no way to set up, and "
            "notification / external_webhook steps whose "
            "real effects should not fire from a test. Never conclude a chain "
            "is untestable because the data it queries does not exist: mock the "
            "query step."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "description": (
                        "Use patch_node for existing-step wiring/config repairs; "
                        "use update_function_source with function_id and "
                        "source_code_path for a source-only repair; "
                        "use generate_workflow only to create a workflow or add, "
                        "replace, or regenerate nodes; use create_connector for "
                        "registered connector configs; use run to execute the "
                        "workflow, with start_node_keys to rerun only a repaired "
                        "step and its downstream, or with trigger_inputs to start "
                        "a webhook-triggered workflow on given inputs; "
                        "wait for a run with the await_background_work tool; "
                        "use get_run to inspect and cancel_run to stop the exact run; "
                        "use set_triggers_enabled with enabled to turn the "
                        "pipeline's automatic triggers on or off."
                    ),
                    "enum": [
                        "create_connector",
                        "generate_workflow",
                        "patch_node",
                        "update_function_source",
                        "run",
                        "wait_for_run",
                        "get_run",
                        "cancel_run",
                        "set_triggers_enabled",
                    ],
                },
                "enabled": {
                    "type": "boolean",
                    "description": (
                        "For action=set_triggers_enabled: true lets this "
                        "pipeline's schedules and event triggers fire, false "
                        "pauses them. This is the whole pipeline on/off switch. "
                        "Attaching a schedule does NOT flip it: a workflow "
                        "reporting triggers_enabled=false never fires on its "
                        "schedule until you set this to true. It does not gate "
                        "action=run, which always runs manually."
                    ),
                },
                "test_case_id": {
                    "type": "string",
                    "description": (
                        "For action=run: run the saved test scenario with this id "
                        "instead of live inputs. The scenario's node_fixtures mock "
                        "their steps, so mocked steps return canned output "
                        "rather than executing (an agent_run step costs nothing "
                        "and stays deterministic, a query step needs no stored "
                        "data, a webhook step fires nothing), and the scenario's assertions "
                        "are evaluated when the run finishes. Scenario ids come "
                        "from query_workflow_automation or from the "
                        "test_scenario_ids returned by generate_workflow. Assertion "
                        "failures fail the run; read run.test_report for the "
                        "per-assertion verdict."
                    ),
                },
                **_trigger_run_properties(),
                "definition_id": {
                    "type": "string",
                    "description": "Workflow UUID. Defaults to active pipeline workspace.",
                },
                "run_id": {
                    "type": "string",
                    "description": (
                        "Run UUID for get_run, wait_for_run, or cancel_run (returned by run "
                        "and query_workflow_automation recent_runs)."
                    ),
                },
                "start_node_keys": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": (
                        "For action=run: rerun only these steps and everything "
                        "downstream of them. Upstream steps are not re-executed; "
                        "their most recent successful output is reused. Use this "
                        "after repairing a step so a slow or expensive upstream "
                        "step (an agent_run node especially) is not paid for "
                        "again. Omit to run the whole workflow. Rejected when an "
                        "upstream step has no successful output to reuse yet: run "
                        "the whole workflow once first."
                    ),
                },
                "timeout_seconds": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 300,
                    "description": (
                        "Bounded wait duration for action=wait_for_run (default 30). "
                        "Use a longer wait when a connector node reports transient-retry "
                        "backoff; its delay grows to 300s between attempts, so short "
                        "waits always expire mid-backoff."
                    ),
                },
                "create_new": {
                    "type": "boolean",
                    "description": (
                        "Set true only when action=generate_workflow must create a new "
                        "pipeline instead of updating the active workspace. Cannot be "
                        "combined with definition_id, workflow_id, or workspace_id."
                    ),
                },
                "workflow_id": {"type": "string"},
                "function_id": {
                    "type": "string",
                    "description": (
                        "Existing function UUID for action=update_function_source. "
                        "It must already be referenced by the selected workflow."
                    ),
                },
                "source_code_path": {
                    "type": "string",
                    "description": (
                        "Conversation run_python workspace-relative UTF-8 source path "
                        "for action=update_function_source."
                    ),
                },
                "document_id": {
                    "type": "string",
                    "description": "Uploaded project document UUID.",
                },
                "name": {"type": "string"},
                "description": {"type": "string"},
                "node_key": {
                    "type": "string",
                    "description": ("Existing workflow node key to patch when action=patch_node."),
                },
                "set": {
                    "type": "object",
                    "description": (
                        "Fields to set when action=patch_node. Supported paths: "
                        "display_name, enabled, position, dependencies, config, "
                        "and nested config paths such as config.upstream_node_key "
                        "or config.parameters.person_entity_id. This preserves "
                        "all unspecified node fields. For agent_run nodes, executable "
                        "config accepts agent_task_id, settings, "
                        "output_name, row_output_role, "
                        "static_input_assets, and ordinary upstream fields only. "
                        "Never write delivery_instruction, output_asset_kind, "
                        "output_format, or output_role into node config; use "
                        "row_output_role for typed rows. To change the durable agent "
                        "instructions or output contract, use generate_workflow with "
                        "agent_nodes."
                    ),
                },
                "unset": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": (
                        "Nested config paths to remove when action=patch_node, "
                        "for example config.row_filter. Only config.* paths are "
                        "accepted."
                    ),
                },
                "connector_type": {
                    "type": "string",
                    "description": (
                        "A registered connector type id; discover the available ids "
                        "via available_connector_types from query_workflow_automation. "
                        "Used only with action=create_connector. "
                        "When a matching type exists but no connector config exists, "
                        "create a connector instead of blocking or coding ingestion. "
                        "If a connector_plan entry matches the requested source and "
                        "carries missing_required_config or requires_credentials, fill "
                        "those config fields and credentials from the prompt where "
                        "present. You may create the connector even with a partial or "
                        "empty config and no credentials: it is persisted as a "
                        "configure-later connector the operator finishes from the "
                        "connector setup UI. Create it now rather than stalling to ask. "
                        "For a live/stream/tick/monitor request, prefer a stream-capable "
                        "type (its available_connector_types entry reports streaming "
                        "support); do not use a polling-only type as the primary source, "
                        "only as secondary context where no stream source exists."
                    ),
                },
                "display_name": {
                    "type": "string",
                    "description": "Human-readable connector name for action=create_connector.",
                },
                "config": {
                    "type": "object",
                    "description": (
                        "Connector config matching the selected connector type's "
                        "config_schema when action=create_connector. May be partial "
                        "or empty: any missing required fields are persisted as a "
                        "configure-later connector the operator completes in the UI. "
                        "Unknown keys and type-mismatched values are still rejected."
                    ),
                },
                "credentials": {
                    "type": "object",
                    "description": (
                        "Connector credentials matching the selected connector type's "
                        "credentials_schema. May be empty even for a credentialed "
                        "source (e.g. S3) when the operator prompt does not contain "
                        "them: the connector is created in a configure-later state and "
                        "the operator supplies the credentials from the connector setup UI. "
                        "Supply the credential fields when the prompt provides them. "
                        "A connector_plan entry with requires_credentials=true names "
                        "the required credential fields in its credentials_schema."
                    ),
                },
                "reuse_credentials_from_connector_id": {
                    "type": "string",
                    "description": (
                        "Optional connector UUID to reuse encrypted credentials from "
                        "the same project and connector type. Prefer this when an "
                        "available_connectors entry for the source has "
                        "has_credentials=true, so the operator is not re-asked for "
                        "credentials already stored on a sibling connector."
                    ),
                },
                "functions": _functions_schema(),
                "agent_nodes": _agent_nodes_schema(),
                "analytics_nodes": _analytics_nodes_schema(),
                "connector_nodes": _connector_nodes_schema(),
                "ontology_nodes": _ontology_nodes_schema(),
                "writeback_nodes": _writeback_nodes_schema(),
                "schedule_cron": {"type": "string"},
                "triggers": {
                    "type": "array",
                    "description": (
                        "Managed trigger specs. Use trigger_type='stream' with "
                        "config.connector_id for durable live connector streams. "
                        "Stream triggers are for websocket/live-feed workflows "
                        "and must not be substituted with cron or interval "
                        "snapshots when the operator asks for live monitoring. "
                        "Connections never sync on their own; for a sync schedule "
                        "give the workflow an interval or cron trigger. When the "
                        "connection itself receives webhook events, use "
                        "trigger_type='connector_event' with config.connector_id. "
                        "For an external system reporting events, use "
                        "trigger_type='webhook' with config.payload_schema as an "
                        "object JSON Schema, a matching realistic config.test_payload, "
                        "and config.rate_limit_per_minute. Bind "
                        "payload values into any node config with an exact object "
                        "such as {'$trigger': 'truck_id'}; never emit CONFIGURE_ "
                        "placeholders. To pass one deterministic value selected by an "
                        "upstream node, use {'$upstream': {'node_key': 'select_unit', "
                        "'field': 'entity_id'}} and declare that node as a dependency. "
                        "The selector must return exactly one value. For "
                        "trigger_type='cron', config must contain the valid five-field "
                        "cron expression under 'schedule'; do not put 'cron', "
                        "'expression', or 'schedule_cron' inside config. The top-level "
                        "schedule_cron convenience field is accepted for generated "
                        "payloads and is normalized before validation. External "
                        "workflows remain draft until an operator provisions the "
                        "trigger secret."
                    ),
                    "items": {
                        "type": "object",
                        "properties": {
                            "trigger_key": {"type": "string"},
                            "trigger_type": {
                                "type": "string",
                                "enum": [
                                    "manual",
                                    "interval",
                                    "cron",
                                    "connector_completion",
                                    "connector_event",
                                    "upstream_materialization",
                                    "webhook",
                                    "stream",
                                ],
                            },
                            "display_name": {"type": "string"},
                            "config": {"type": "object"},
                            "enabled": {"type": "boolean"},
                        },
                        "required": ["trigger_type", "config"],
                    },
                },
                "test_scenarios": {
                    "type": "array",
                    "description": (
                        "Saved sandbox tests for the workflow. Every generated or changed "
                        "workflow must include at least one realistic scenario with the "
                        "external event payload and business-outcome assertions. Assertions "
                        "target node status, row_count, operation_runs, or output_count. "
                        "Use node_fixtures to mock any step the test should not really "
                        "execute, so the whole chain is verified without it. Mock rows are "
                        "checked against what the downstream steps actually require, so a "
                        "wiring mistake fails the test by field name in seconds instead of "
                        "after a live agent run."
                    ),
                    "items": {
                        "type": "object",
                        "properties": {
                            "id": {"type": "string"},
                            "name": {"type": "string"},
                            "trigger_payload": {"type": "object"},
                            "node_fixtures": {
                                "type": "object",
                                "description": (
                                    "node_key -> {rows: [...]}, a mock for that step. The "
                                    "step is NOT executed during this test; the rows become "
                                    "its output and every step downstream runs for real "
                                    "against them. Nothing is written or persisted. ANY "
                                    "step type can be mocked: mock every agent_run so the "
                                    "chain is cheap to test, mock ontology_query and other "
                                    "data-reading steps so the test does not depend on "
                                    "stored data existing, and mock notification, "
                                    "and external_webhook so a test run "
                                    "causes no real effects. A step that reads no rows still "
                                    'takes {"rows": []}. Rows must carry the fields '
                                    "downstream nodes require ("
                                    "consumer: the target id field, and the parameters field "
                                    "when configured), or the mocked step fails naming the "
                                    "missing field. A mock must also publish under a role its "
                                    "consumer reads; the default is the role the real step "
                                    "would have emitted, so only set 'role' to override it."
                                ),
                                "additionalProperties": {
                                    "type": "object",
                                    "properties": {
                                        "rows": {
                                            "type": "array",
                                            "items": {"type": "object"},
                                        },
                                        "role": {
                                            "type": "string",
                                            "description": (
                                                "Output role override. Defaults to the role "
                                                "a real step of this type emits, then to "
                                                "whatever the downstream consumer reads. "
                                                "Rarely needed."
                                            ),
                                        },
                                        "asset_id": {
                                            "type": "string",
                                            "description": (
                                                "Mock a step whose real output is a "
                                                "materialized table by referencing an "
                                                "existing DataTable id instead of inline "
                                                "rows. Creates nothing."
                                            ),
                                        },
                                    },
                                },
                            },
                            "assertions": {
                                "type": "array",
                                "items": {
                                    "type": "object",
                                    "properties": {
                                        "id": {"type": "string"},
                                        "label": {"type": "string"},
                                        "node_key": {"type": "string"},
                                        "metric": {
                                            "type": "string",
                                            "enum": [
                                                "status",
                                                "row_count",
                                                "operation_runs",
                                                "output_count",
                                            ],
                                        },
                                        "operator": {
                                            "type": "string",
                                            "enum": ["equals", "at_least", "at_most"],
                                        },
                                        "expected": {
                                            "oneOf": [
                                                {"type": "string"},
                                                {"type": "number"},
                                            ]
                                        },
                                    },
                                    "required": [
                                        "id",
                                        "label",
                                        "node_key",
                                        "metric",
                                        "operator",
                                        "expected",
                                    ],
                                },
                            },
                        },
                        "required": ["id", "name", "trigger_payload", "assertions"],
                    },
                },
            },
            "required": ["action"],
        },
    }
