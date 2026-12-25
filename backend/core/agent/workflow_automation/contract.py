"""Automation Builder contract returned to agent planning tools."""

from __future__ import annotations

from typing import Any

from backend.core.agent.blockers import agent_blocker
from backend.core.agent.workflow_automation.function_source_policy import function_package_catalog


def workflow_blocker(
    message: str,
    *,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Structured blocker result shared by the workflow-automation tools.

    ``extra`` carries optional actionable fields (e.g. a ``package_approval``
    block naming requestable packages the operator can approve) so the UI can
    render an approve action instead of a dead-end error.
    """
    return agent_blocker("workflow_automation_blocker", message, extra=extra)


def package_approval_blocker(
    message: str,
    *,
    blocked_imports: list[str],
    requestable_packages: list[str],
) -> dict[str, Any]:
    """Blocker that offers the operator an approve-this-package action.

    Surfaced when generated function code imports an undeclared but requestable
    first-party package. The UI renders the ``package_approval`` action; once the
    operator approves, the agent re-authors the function with the package
    declared in ``package_requirements`` and proceeds.
    """
    # Callers only build this blocker when there is at least one requestable
    # package (otherwise they fall back to a plain workflow_blocker).
    return workflow_blocker(
        message,
        extra={
            "package_approval": {
                "blocked_imports": blocked_imports,
                "requestable_packages": requestable_packages,
                "approve_action": "review_function_package_request",
                "operator_prompt": (
                    f"Approve {', '.join(requestable_packages)} so this pipeline can run?"
                ),
            }
        },
    )


def automation_builder_contract() -> dict[str, Any]:
    package_catalog = function_package_catalog()
    return {
        "authoring_posture": {
            "default": (
                "Model multi-step stateful business work as durable ontology objects "
                "and governed operation transitions. Agents may research, classify, "
                "or draft inputs, but their prose, conversations, and row handoffs "
                "are not the system of record."
            ),
            "required_operational_capabilities": [
                "stable object identity and project-scoped reuse",
                "explicit object states and governed transitions",
                "approval and side-effect policy",
                "auditable inputs, evidence, results, and failures",
                "idempotent retry, resume, and recovery",
            ],
            "agent_role": (
                "Use agent nodes only when deterministic code cannot meet the quality "
                "bar: for bounded semantic judgment, identity interpretation, or "
                "variable prose. Materialize their validated facts into ontology "
                "entities/relationships through governed operations before downstream "
                "actions consume them."
            ),
            "explicit_override": (
                "A lightweight agent chain is allowed when the operator explicitly "
                "requests it or the work is genuinely stateless. Treat that as a "
                "deliberate exception, never the default architecture for a complex "
                "stateful operation."
            ),
            "recurring_ingestion_boundary": (
                "For a broad or recurring collection, separate one-time source "
                "discovery from scheduled execution. Perform discovery in the active chat "
                "with direct read-only research tools, one unresolved target at a time. "
                "Do not create connectors or workflows, launch bulk crawls, or fan out a "
                "grid of guessed URLs to learn source mechanics. Inspect real current and "
                "historical examples, discover source families and traversal rules, and persist a "
                "source registry plus crawl recipe. Before calling "
                "generate_workflow, verify the registry, traversal rule, stable "
                "keys, output fields, and one representative parse in the current "
                "agent run. Then build connector_sync, "
                "deterministic transform/parser, validation, incremental upsert, and "
                "ontology-materialization steps. Never put discovery, crawling, "
                "enrichment, and ontology writes for every record into one scheduled "
                "agent node or represent discovery as an agent_nodes step. Use an "
                "agent only for a bounded unstructured extraction exception; "
                "the pipeline owns polling, cursors, idempotency, provenance, retries, "
                "and durable run status. If discovery is incomplete or the sample "
                "parse fails, do not call generate_workflow: continue discovery or "
                "report the concrete blocker instead of creating speculative sources."
            ),
        },
        "related_entity_collection_pattern": {
            "when_to_use": (
                "Use a governed upsert_related_entities effect when research produces a "
                "variable non-empty collection that must become durable related objects, "
                "such as named contacts for an account or parish."
            ),
            "effect_example": {
                "kind": "upsert_related_entities",
                "parameter": "contacts",
                "entity_type": "person",
                "identity_field": "email",
                "identity_property": "email",
                "canonical_name_field": "name",
                "required_item_fields": ["role", "source_url", "evidence"],
                "properties": {
                    "email": {"item_field": "email"},
                    "role": {"item_field": "role"},
                    "source_url": {"item_field": "source_url"},
                    "evidence": {"item_field": "evidence"},
                },
                "relationship_type": "use_an_active_typed_relationship_name",
                "direction": "related_to_target",
                "relationship_properties": {
                    "role": {"item_field": "role"},
                    "source_url": {"item_field": "source_url"},
                },
                "max_items": 100,
            },
            "invariants": [
                "The parameter must be a non-empty array; one verified result is "
                "valid best effort.",
                "The whole collection validates before writes begin.",
                "Stable identities are project-scoped, normalized, concurrency-safe, and reused.",
                "Entity and relationship writes retain operation lineage and sandbox isolation.",
            ],
        },
        "dag_pattern": [
            "connector_nodes for external data ingress",
            "functions for generated transform code only",
            "analytics_nodes for deterministic live/event analytics",
            "ontology_nodes for governed ontology operation chains "
            "(ontology_query for reads) and row enrichment (geocode, web_enrich); "
            "operator approval is intrinsic to governed operations, never a node; "
            "dependencies, not list position, define action order",
            "writeback_nodes for external delivery or first-party side effects",
        ],
        "planning_order": [
            "If the request is a recurring or broad source collection, route it "
            "through the recurring_ingestion_boundary first: run source discovery "
            "and mapping in the current agent run, verify one sample parse, persist "
            "the source registry, and only then call generate_workflow. The created "
            "pipeline must not contain a discovery agent node. Do not author a "
            "single agent node that discovers and refreshes the entire collection. "
            "If discovery or the sample parse is incomplete, do not generate a "
            "speculative workflow; continue discovery or report the blocker.",
            "First decide where durable business identity and state live. For any "
            "multi-step workflow that creates, enriches, reviews, approves, sends, "
            "retries, or remembers prior work, compose ontology objects and governed "
            "operation transitions before adding agent tasks. Do not substitute an "
            "agent-to-agent row chain for the operational model unless the operator "
            "explicitly overrides this default.",
            "Outbound delivery of operational content (emails to prospects, "
            "follow-ups, replies) is a governed operation, never a notification "
            "node: define an operation type with execution_adapter='email' on the "
            "operational object (via the operations control) and wire "
            "an operational rule so every send is approved, transitions object "
            "state, and is audited. Notification nodes are human alerts and "
            "digests only. A workflow whose object states never advance "
            "(drafted but never sent, approved but never executed) is "
            "incomplete, not conservative.",
            "Call query_workflow_automation before changing a workflow.",
            "For a narrow repair to an existing step, call "
            "control_workflow_automation action=patch_node with node_key, set "
            "and/or unset. Use patch_node "
            "for changes to config.upstream_node_key, dependencies, row_filter, "
            "operation parameters, target id fields, enabled state, position, or "
            "display name. Do not call generate_workflow with an empty or "
            "patch-shaped payload for these edits.",
            "After any workflow mutation, verify it with a preview/sandbox run before "
            "claiming success: node completion alone is not proof, inspect the run "
            "outputs. Business-outcome tests are optional - do not author one unless the "
            "operator asks - but if the workflow already has saved tests, run them and "
            "repair failures before calling it ready.",
            "Never create or cancel Live governed operations as a workflow repair "
            "probe. Test the workflow in its project branch. Live pipelines are "
            "inherited read-only there, so create or reuse the branch-local draft "
            "copy before editing it.",
            "Reuse an available_connectors entry only when it matches both the "
            "source and the required execution mode. A live/stream/tick/monitor "
            "request must not reuse polling-only connectors as the primary feed.",
            "For schema-driven Firecrawl extraction, inspect the configured "
            "connector's execution_capabilities.structured_extraction before "
            "authoring a node. When recommended_execution='agent_task', never "
            "use that connector in connector_nodes: author a build-mode agent_nodes "
            "step whose goal paginates firecrawl_extract source_markdown_chunk calls, "
            "sending chunk_records on every next call until source_truncated=false, "
            "validates the server-checkpointed records, pages validated_records until "
            "validated_records_truncated=false, and materializes only those validated "
            "records. When "
            "repairing an existing connector_sync step, "
            "replace it with the agent node under the same node_key. "
            "Native connector extraction is valid only "
            "when recommended_execution='native_connector'.",
            "If no config exists but a matching available_connector_types entry exists, "
            "call control_workflow_automation action=create_connector instead of "
            "returning a blocker.",
            "Call query_workflow_automation with connector_type set to the chosen type "
            "and build the create_connector payload from the config_schema and "
            "credentials_schema it returns; do not invent field names. Generic HTTP "
            "and REST APIs are the http_dataset type (aliases: http, http_api, "
            "rest, rest_api), which takes dataset_url plus data_format, "
            "output_table_name and primary_key, with any bearer/API token supplied "
            "as the api_key credential, never embedded in workflow code.",
            "For repeatable retrieval of ordinary web pages from a URL list or a "
            "DataTable column, use the web_pages connector. Its automatic mode uses "
            "native HTTP first, falls back to Firecrawl only for blocked or "
            "JavaScript-rendered pages, preserves URL-level errors and input metadata, "
            "and resumes durable batches. Do not hardcode one Firecrawl connector per "
            "URL batch or put the collection loop in an agent node.",
            "A rejected create_connector payload is a payload error, not a missing "
            "capability: the error names the registered type and the fields it "
            "accepts. Correct the payload and retry. Never report a registered "
            "connector type as unavailable, and never fall back to writing API "
            "calls or tokens into function source code.",
            "For live crypto monitoring, create/use stream-capable connectors: "
            "hyperliquid_market_data for HYPE/Hyperliquid symbols and "
            "coinbase_market_data for Coinbase product feeds. For live equity quotes, "
            "create/use yahoo_finance_live_market_data. Add trigger_type='stream' "
            "for each live connector. CoinGecko and historical Yahoo Finance are "
            "polling connectors and may only be secondary context in live workflows.",
            "When the operator says an external source reports or sends an event, "
            "author one webhook trigger with a strict object payload_schema and a "
            "matching realistic test_payload. Include "
            "stable event identity and every field the workflow consumes. Bind values "
            "with exact {'$trigger': 'field.path'} objects in node config. Do not add a "
            "manual trigger to a graph that requires trigger bindings, do not invent "
            "fixed entity UUIDs, and never emit CONFIGURE_ placeholders. Leave the "
            "definition draft until the operator provisions its HMAC secret. Pass "
            "a deterministic selection into later configs with an exact $upstream "
            "binding naming its dependency node and output field; never copy the "
            "selected entity UUID into static parameters.",
            "For anomaly, volatility, drawdown, stale-feed, duplicate, jump, quiet-period, "
            "or review-table requests, use analytics_nodes or deterministic functions "
            "that write inspectable table outputs; do not use an agent node as the "
            "only analytics step.",
            "Only return a blocker when the connector type is unregistered, OAuth-gated, "
            "missing required credentials/settings, or the requested package is not "
            "approved/requestable.",
            "Use context_assets from chat uploads as templates, examples, or evidence; "
            "do not read uploaded files directly from function source code.",
            "If the user asks to create, build, or set up a pipeline, call "
            "generate_workflow in the same turn. Only add notification or webhook "
            "writeback_nodes when the operator explicitly asks to send, email, "
            "notify, post, or call a webhook; visual review tables should be "
            "datatable/file outputs, not unconfigured delivery nodes.",
            "If the user asks to fix, repair, reconnect, rewire, enable, disable, "
            "or change settings for an existing node, call patch_node instead of "
            "generate_workflow unless the fix truly requires adding/replacing nodes.",
        ],
        "datatable_output_pattern": {
            "operation_manifest": (
                "When generated code creates table rows, return an output object "
                "with asset_kind='datatable', rows=[...], columns=[...], and "
                "display_name. The runtime materializes the DataTable through "
                "Lodge's governed writer."
            ),
            "writeback_node": (
                "Do not add a datatable_materialization node for ordinary table "
                "outputs. Runs materialize declared table outputs "
                "automatically. The exception is mode='apply_mapping' (Map into "
                "ontology), the step that turns live connector tables into entities. Add an "
                "explicit writeback node only for a "
                "separate operator-requested delivery or side effect, and do "
                "not require a fixed datatable_id before the upstream run has "
                "produced the table."
            ),
            "blocked_role": (
                "Do not call pandas file readers, database writers, filesystem "
                "writes, or external APIs to create output tables."
            ),
        },
        "file_output_pattern": {
            "operation_manifest": (
                "When generated code creates a report or file, build the bytes in "
                "memory and return an output object with asset_kind='file', "
                "filename, content_type, content_base64, display_name, role, and "
                "optional extracted text. The runtime stores the blob, creates the "
                "File asset, keeps optional preview text when supplied, and records "
                "lineage/provenance. A PNG or WebP output may also carry geo_overlay "
                "{key, label, bounds: [west, south, east, north] in WGS84, opacity?, "
                "draw_order? (below 0 under the zones), legend? {title?, stops: "
                "[{color, label}]}, entity_id?}; the runtime then publishes it as the "
                "project map overlay key, replacing the previous run's image (Main "
                "only)."
            ),
            "example": (
                "import base64\n"
                "from io import BytesIO\n"
                "from docx import Document\n\n"
                "def run(context):\n"
                "    doc = Document()\n"
                "    doc.add_heading('Audit report', level=1)\n"
                "    doc.add_paragraph('Generated from workflow inputs.')\n"
                "    out = BytesIO()\n"
                "    doc.save(out)\n"
                "    return {'outputs': [{'asset_kind': 'file', "
                "'role': 'generated_report', 'display_name': 'Audit report', "
                "'filename': 'audit-report.docx', "
                "'content_type': 'application/vnd.openxmlformats-officedocument."
                "wordprocessingml.document', "
                "'content_base64': base64.b64encode(out.getvalue()).decode('ascii'), "
                "'text': 'Audit report\\nGenerated from workflow inputs.'}]}"
            ),
            "blocked_role": (
                "Do not create file-type-specific pipeline nodes or template "
                "libraries just to generate DOCX/PDF outputs."
            ),
            "document_output": (
                "For text or HTML that should become searchable Lodge documents, "
                "return an output with asset_kind='document', filename, "
                "content_type (e.g. 'text/html'), and content_base64. Binary "
                "formats such as DOCX/XLSX must use asset_kind='file'. Never "
                "return a bare DataFrame, list, rows object, or document object."
            ),
            "input_files": (
                "Static document inputs with original blobs include "
                "content_base64, mime_type, display_name, and size_bytes. For "
                "spreadsheet/workbook templates, create a function node that "
                "uses openpyxl.load_workbook(BytesIO(base64.b64decode(input['content_base64'])), "
                "keep_vba=True) and returns the completed workbook as a file "
                "output with content_base64. Do not fall back to a narrative "
                "agent report when the requested output is a filled workbook."
            ),
        },
        "hard_boundaries": [
            "Agent conversations, prose, and transient row bundles are not durable "
            "business state. Stateful workflows must persist identity, facts, "
            "relationships, and transitions in governed ontology/operation surfaces "
            "unless the operator explicitly requests a lightweight exception.",
            "Do not fetch external data in function source code.",
            "Do not write to filesystem paths, send webhooks, emails, database "
            "updates, or external API calls in function source code. Generated "
            "files must be returned as in-memory bytes in outputs[].",
            "Do not create connector implementations from chat. If the required "
            "source exists in available_connector_types, create a governed "
            "connector config with control_workflow_automation action=create_connector.",
            "If the required source type is not registered or requires OAuth, "
            "return a blocker instead of coding around the boundary.",
        ],
        "connector_creation": {
            "tool_action": "create_connector",
            "allowed_role": (
                "Instantiate registered, non-OAuth first-party connector types "
                "as project connector configs."
            ),
            "when_no_existing_config": (
                "If query_workflow_automation lists a suitable "
                "available_connector_types entry but available_connectors has no "
                "matching config, call create_connector with schema-valid config and "
                "credentials rather than blocking or writing ingestion code."
            ),
            "needs_credentials_or_config": (
                "When a connector_plan entry carries requires_credentials=true or "
                "missing_required_config (e.g. S3 needs bucket, region, and AWS "
                "credentials), call action=create_connector with whatever config "
                "fields the operator prompt provides. You do NOT need every required "
                "field or any credentials to create it: create_connector accepts a "
                "partial or empty config and persists a configure-later connector "
                "(status configuration_required) the operator finishes from the "
                "connector setup UI. Do this immediately instead of stalling or repeating "
                "a question; never loop asking for a bucket or AWS keys before "
                "creating the connector. Reference the returned connector_id in "
                "connector_nodes (the node is wired normally; the connector keeps "
                "status configuration_required and the run is gated until the "
                "operator finishes setup from the connector setup UI). An "
                "available_connectors entry with has_credentials=true can be reused "
                "via reuse_credentials_from_connector_id instead of re-asking."
            ),
            "then": (
                "Use the returned connector.id in connector_nodes[].config.connector_id "
                "when generating the visual workflow DAG."
            ),
            "blocked_role": (
                "Do not write arbitrary connector code or make function source code "
                "perform ingestion."
            ),
        },
        "function_interface": {
            "entrypoint": "def run(context): ...",
            "allowed_role": "Transform workflow inputs and settings into declared outputs.",
            "context_contract": [
                "context is a plain dict, not an object.",
                "Read workflow inputs with inputs = context.get('inputs', []).",
                "inputs is a list of input asset dicts; do not call values(), "
                "items(), or keys() on it.",
                "Find the needed input by role, upstream_node_key, or asset_kind.",
                "Read table rows with input_asset.get('rows', []).",
                "Return {'outputs': [...]} with explicit output manifest objects.",
                "Do not return a bare DataFrame, list, or rows object.",
            ],
            "datatable_example": (
                "def run(context):\n"
                "    inputs = context.get('inputs', [])\n"
                "    source = next((item for item in inputs "
                "if item.get('asset_kind') == 'datatable'), {})\n"
                "    rows = source.get('rows', [])\n"
                "    output_rows = [{'symbol': row.get('symbol'), "
                "'price': row.get('price')} for row in rows]\n"
                "    return {'outputs': [{'asset_kind': 'datatable', "
                "'role': 'normalized_prices', "
                "'display_name': 'Normalized Prices', "
                "'columns': ['symbol', 'price'], 'rows': output_rows}]}"
            ),
            "file_example": (
                "import base64\n"
                "from io import BytesIO\n"
                "from docx import Document\n\n"
                "def run(context):\n"
                "    doc = Document()\n"
                "    doc.add_heading('Audit report', level=1)\n"
                "    out = BytesIO()\n"
                "    doc.save(out)\n"
                "    return {'outputs': [{'asset_kind': 'file', "
                "'role': 'generated_report', 'display_name': 'Audit report', "
                "'filename': 'audit-report.docx', "
                "'content_type': 'application/vnd.openxmlformats-officedocument."
                "wordprocessingml.document', "
                "'content_base64': base64.b64encode(out.getvalue()).decode('ascii'), "
                "'text': 'Audit report'}]}"
            ),
            "blocked_io": [
                "network",
                "filesystem paths",
                "process",
                "environment",
                "database clients",
                "cloud clients",
            ],
        },
        "package_policy": {
            "summary": (
                "Declare Python registry dependencies in package_requirements, "
                "including extras and versions when needed. Packages outside "
                "the standard set create project approval requests and the "
                "function waits for approval. Pure-stdlib "
                "decompression (gzip, zlib, bz2, lzma) needs no package request. "
                "If generation returns a package_approval blocker, the function "
                "imported a requestable package without declaring it: re-author "
                "the function with that package in package_requirements (which "
                "raises an admin approval request), then proceed once the "
                "operator approves it."
            ),
            **package_catalog,
        },
    }


def automation_builder_contract_prompt() -> str:
    """Render the builder contract as a system-prompt section.

    Delivered in the prompt rather than as a tool result: at ~16K characters
    the contract is twice the per-tool-result budget, so as a result it was
    always truncated (and, once in history, re-sent truncated every turn).
    Rendered as compact text rather than JSON, which drops the structural
    punctuation the model does not need.
    """
    contract = automation_builder_contract()
    lines: list[str] = ["Pipeline contract (authoritative for workflow authoring):"]

    def render(value: object, indent: str) -> None:
        if isinstance(value, dict):
            for key, item in value.items():
                if isinstance(item, (dict, list)):
                    lines.append(f"{indent}{key}:")
                    render(item, indent + "  ")
                else:
                    lines.append(f"{indent}{key}: {item}")
        elif isinstance(value, list):
            for item in value:
                if isinstance(item, (dict, list)):
                    render(item, indent + "  ")
                else:
                    lines.append(f"{indent}- {item}")
        else:
            lines.append(f"{indent}{value}")

    render(contract, "  ")
    return "\n".join(lines)
