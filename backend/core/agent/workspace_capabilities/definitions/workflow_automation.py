"""Automation Builder workspace capability."""

from __future__ import annotations

from backend.core.agent.workspace_capabilities.contracts import WorkspaceCapability
from backend.core.agent.workspace_capabilities.factories import (
    _create_default_workflow_automation,
)
from backend.core.agent.workspace_capabilities.summaries import (
    _summarize_workflow_automation,
)

WORKFLOW_AUTOMATION_CAPABILITY = WorkspaceCapability(
    workspace_type="workflow_automation",
    workspace_kind="workflow_automation",
    label="Pipeline",
    query_tool_names=("query_workflow_automation",),
    control_tool_names=("control_workflow_automation",),
    context_keys=(
        "workspace_id",
        "workflow_id",
        "definition_id",
        "active_tab",
        "selected_node_key",
        "selected_run_id",
    ),
    query_guidance=(
        "Use query_workflow_automation to inspect pipelines, "
        "available source connectors, the project's available governed "
        "operation types (available_operations: their name, target_entity_type, "
        "allowed_source_states, resulting_state, requires_approval), nodes, "
        "triggers, generated function source, package access requests, graph "
        "warnings, and recent runs. BEFORE composing a flow that acts on "
        "ontology objects, read available_operations so you use the exact "
        "operation-type names that already exist. For recurring source "
        "collection, also inspect connector capabilities and existing "
        "source-registry inputs before choosing node types."
    ),
    control_guidance=(
        "Use control_workflow_automation for pipeline mutations: "
        "create governed connector configs from registered connector types, "
        "generate a workflow into the active pipeline workspace, patch "
        "existing step config/dependencies/enablement/position/display name "
        "with action='patch_node', and configure existing connector/writeback "
        "nodes. Use action='patch_node' for narrow repair requests like "
        "changing a selected node's upstream source, run-order dependencies, "
        "row filter, object id field, operation parameters, or enabled state; "
        "do not call generate_workflow for those patch-shaped edits. "
        "For complex or stateful work, start from the durable operating model: "
        "ontology entities for business identity and facts, governed operation "
        "types for transitions/approvals/side effects. Operational rules, not "
        "pipeline nodes, act on those objects. Agent "
        "nodes may research or exercise bounded judgment, but must not become the "
        "system of record or replace operational state. Use an agent-only chain "
        "only when the operator explicitly requests a lightweight design or the "
        "workflow is genuinely stateless. For a recurring or broad source "
        "collection, split the work into a one-time agent-led discovery stage "
        "and a repeatable connector/parser/materialization pipeline. The discovery "
        "stage happens in the current authoring run before generate_workflow, not "
        "as an agent_nodes step in the recurring graph. Persist a source registry "
        "and crawl recipe; scheduled runs must not use one agent "
        "node to discover, crawl, enrich, and write every record. Agent nodes "
        "are reserved for bounded unstructured exceptions and may not own the "
        "polling loop, cursor, idempotency, or durable ingest state. "
        "If discovery or a representative parse is incomplete, do not generate "
        "a speculative workflow; continue discovery or report the blocker. "
        "Operator requests that say set up, "
        "create, build, automate, schedule, recurring, live, stream, monitor, "
        "alert, notify, sync, ingest, connector, pipeline, or workflow belong "
        "here first. Other workspaces may be outputs or review surfaces, but "
        "they are not substitutes for creating the governed pipeline. Do not "
        "claim a similar existing workflow already satisfies a set-up request "
        "unless you inspect its nodes and triggers in the current turn and every "
        "requested source, symbol, stream trigger, output table, review table, "
        "and anomaly/alert condition is present. Generate or repair the workflow "
        "when any requested part is missing or only implied by a downstream "
        "workspace."
    ),
    command_shape=(
        "control_workflow_automation accepts action='patch_node' with "
        "node_key, set, unset? to patch one existing node "
        "without reconstructing the graph. Supported set paths include "
        "display_name, enabled, position, dependencies, config, and nested "
        "config paths like config.upstream_node_key, "
        "config.target_entity_id_field, and "
        "config.parameters.person_entity_id. Use "
        "action='generate_workflow' with "
        "name?, description?, connector_nodes?, functions?, agent_nodes?, "
        "analytics_nodes?, ontology_nodes?, writeback_nodes?, "
        "triggers?, schedule_cron?. At least one connector node, "
        "function, agent node, or writeback node is required, but generated "
        "agent nodes still satisfy the legacy rule: At least one connector node, "
        "function, or writeback node is required when no agent node is present. "
        "functions are optional when a connector-only, agent-task, or writeback-only "
        "managed DAG is the right workflow. ontology_nodes are the first-party "
        "steps for governed ontology operations: ontology_query selects ontology "
        "objects by type/name/property/state/link filters; "
        "creates governed operation runs of an operation type for each incoming "
        "geocode adds coordinates to incoming rows; web_enrich adds web search "
        "results per row. Generated ontology/action nodes must declare "
        "dependencies explicitly: config.upstream_node_key is the row source, "
        "dependencies are the run-order gates, and every branch that must finish "
        "first must be listed. It targets definition_id, workflow_id, "
        "workspace_id, or the active pipeline workspace. It also accepts "
        "action='create_connector' "
        "with connector_type, display_name, config, credentials?, and "
        "reuse_credentials_from_connector_id?."
    ),
    completion_guidance=(
        "After generating a workflow, inspect query_workflow_automation and "
        "summarize any remaining setup in plain operator language before "
        "claiming delivery is ready. If the workflow can be built but needs an "
        "operator credential, alert route, or destination, still build and run "
        "it: your project branch is what keeps it off Main. Do not call those "
        "setup requirements blockers, and do not include internal IDs or "
        "version numbers in the normal chat answer."
    ),
    cautions=(
        "A chain of agent_run nodes is not an operational state machine. When "
        "work must remember targets, avoid duplicates, materialize entities or "
        "relationships, pause for review, send side effects, retry, or recover, "
        "put those responsibilities in durable ontology objects and governed "
        "operations. Agent row handoffs may feed those boundaries but may not "
        "replace them unless the operator explicitly overrides the default.",
        "A scheduled agent-only workflow is not a source synchronization design. "
        "When the request names many similarly shaped pages, a roster/listing, "
        "historical coverage, or recurring refresh, discover sources once and "
        "persist a registry, then use connector_sync plus deterministic function "
        "and ontology materialization nodes. Do not put the whole crawl/enrichment "
        "loop in one agent goal: that path is expensive, non-idempotent, and "
        "cannot resume at a precise source row. Keep any agent step bounded to "
        "an explicitly unstructured input and preserve its output as inspectable "
        "rows with provenance.",
        "A pipeline never acts on ontology objects. Governed actions - "
        "approving, sending, transitioning state - belong to operational "
        "RULES in the Operations workspace, which fire per object so one "
        "object waiting on approval never blocks another. Never reimplement "
        "review queues, approval decisions, or state changes as custom python "
        "functions[] either; that routes around the state machine and the "
        "audit trail.",
        "Map EVERY governed action the policy describes (flag, assemble, "
        "submit, approve, dispatch, reassign, ...) to an existing operation "
        "type, and fire it from an operational rule rather than a pipeline "
        "node. Do NOT hand a governed, state-changing action "
        "to an agent_run node or a custom functions[] entry - those cannot "
        "transition object state, gate on approval, or be tested against the "
        "state machine. If the policy needs a governed action that has no "
        "matching operation type in available_operations, create it first "
        "(create_operation_type on the operations workspace: target entity "
        "type, allowed_source_states, resulting_state, and requires_approval "
        "for actions the operator must approve), then compose it.",
        "Workflow loops live in the operations' STATE MACHINES, never in "
        "pipeline edges: a revision flow (needs_revision back to review) is "
        "state transitions on the same objects, so the pipeline DAG stays "
        "acyclic - never wire a later step's dependency back to an earlier "
        "step. When updating an existing pipeline, dependencies may "
        "reference node_keys already on the canvas.",
        "When email delivery happens through a governed ontology operation "
        "(side_effect_kind email, e.g. a send-approved-email operation), do "
        "NOT add an email/notification writeback node for the send - the "
        "operation IS the delivery. Notification writebacks are only for "
        "notifying operators and need their own delivery_destination.",
        "Before blocking on missing connector configs, check available_connector_types; "
        "when a registered non-OAuth type matches the requested source, call "
        "create_connector and then use that connector id in connector_nodes.",
        "Do not generate source connector implementations dynamically; create "
        "governed configs for registered non-OAuth connector types, then use "
        "their ids in connector_sync nodes.",
        "Generated function code must follow the run(context) + outputs[] "
        "manifest contract in automation_contract.function_interface from "
        "query_workflow_automation (entrypoint, context/inputs access, blocked "
        "I/O, and datatable/file/document output manifests).",
        "Use chat-uploaded context assets as templates or examples through the "
        "workflow context; do not read uploaded files directly from function code.",
        "For existing-step wiring/config fixes, call control_workflow_automation "
        "with action='patch_node'. Do not call generate_workflow with an empty "
        "or patch-shaped payload; generate_workflow requires node-generation "
        "sections and is the wrong tool for changing only config.upstream_node_key, "
        "dependencies, parameters, filters, target id fields, enabled state, "
        "position, or display name.",
        "For document/report generation that requires judgment, citations, or "
        "Lodge research tools, prefer an agent_nodes entry whose output_contract "
        "requires a downloadable file or workspace with citations and "
        "provenance. Use generated function file outputs only for deterministic "
        "code-built files.",
        "For requests like 'email/send this every week', use managed writeback_nodes "
        "such as notification or external_webhook after the document-producing node. "
        "If the destination is not configured yet, create the writeback node disabled "
        "or with explicit missing settings so the operator can configure it; do not "
        "block the whole workflow solely because the delivery destination is missing. "
        "Never ask an operator for channel_id; build the draft workflow first and "
        "let the node UI collect delivery settings. After creating a workflow with "
        "a disabled/configuration_required delivery node, report that the draft "
        "pipeline is testable and that live delivery needs an email destination "
        "configured in the Email node; do not call the workflow blocked, do not "
        "mention channel_id, and do not ask whether to build the workflow or use "
        "a different delivery mechanism after the draft workflow already exists. "
        "Do not add generic follow-up offers such as 'If you want, I can help...' "
        "after completing the requested pipeline.",
        "Plain operator requests such as 'do this every Friday and send it to me' "
        "imply the product defaults: infer the attached template, create a "
        "scheduled agent task to produce a professional downloadable document, "
        "require citations/provenance for claims, and add configurable managed "
        "delivery. The operator should not need to say DOCX, provenance, or "
        "downloadable for those defaults. Preserve the user's plain wording in "
        "agent_nodes[].goal_prompt; put product defaults in contracts and node config.",
        "If a required connector type is unregistered, OAuth-gated, or a package "
        "is unavailable for external ingestion or deterministic function execution, "
        "surface the blocker instead of coding around the platform boundary.",
        "Operator approval is intrinsic to governed ontology operations: when an "
        "operation type's approval_policy requires approval, the proposed run "
        "waits in the Approvals queue. The wait is on the OBJECT, not on any "
        "run - a pipeline never parks for a person. Never model approval as a "
        "writeback, notification, or analysis node.",
        "notification writeback nodes accept only the config keys in their node "
        "schema (destination, channel_id, delivery_destination, from_address, "
        "upstream_node_key, ...). Never invent keys such as instructions, "
        "purpose, or review_actions.",
        "email delivery (writeback nodes and email operation adapters) supports "
        "provider 'resend' (default; tenant API key + from_address) or 'gmail' "
        "(sends AS the project's connected Gmail connector account; no "
        "from_address; optional connector_id when several Gmail connectors "
        "exist).",
        "For governed operations over ontology objects, author operational "
        "rules rather than Python functions that re-filter rows. Use "
        "ontology_query object_state/property filters so re-runs stay "
        "idempotent and already-processed objects are not re-selected. "
        "Never rely on canvas position, list order, or "
        "same-depth topological sorting for sequencing; encode every required "
        "run-after edge in dependencies.",
    ),
    test_marker=(
        "backend/tests/contracts/agent/test_workspace_capability_contract.py"
        "::test_registry_contract"
    ),
    summarize=_summarize_workflow_automation,
    create_default_workspace=_create_default_workflow_automation,
)

__all__ = ["WORKFLOW_AUTOMATION_CAPABILITY"]
