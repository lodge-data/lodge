"""Build-mode capability metadata outside workspace-owned tools.

Workspace capabilities describe panes the agent can open and control.
This module covers build operations that are not owned by a single
workspace tab, such as wiring a connector sync to a downstream
transform through managed pipelines.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class BuildControlCapability:
    capability_kind: str
    label: str
    control_tool: str
    control_guidance: str
    command_shape: str
    completion_guidance: str
    cautions: tuple[str, ...] = ()

    def as_dict(self) -> dict:
        return {
            "capability_kind": self.capability_kind,
            "label": self.label,
            "control_tool": self.control_tool,
            "control_guidance": self.control_guidance,
            "command_shape": self.command_shape,
            "completion_rule": self.completion_guidance,
            "cautions": list(self.cautions),
        }


_CAPABILITIES: tuple[BuildControlCapability, ...] = (
    BuildControlCapability(
        capability_kind="engagement",
        label="End-to-end engagement",
        control_tool="control_engagement",
        control_guidance=(
            "Use this when the operator wants Lodge to take a dataset all the "
            "way to a finished deliverable (import raw data -> ontology and "
            "operations -> governed deliverable pipeline) rather than one "
            "isolated task. Start an engagement (name, goal), fetch the "
            "playbook with action='get_playbook', and follow its stages in "
            "order, recording verification numbers in stage notes and parking "
            "operator-consent gates instead of pushing through them. The plan "
            "is durable: on any later session, action='get_engagement' "
            "restores exactly where the journey stands - resume from the "
            "plan, not from chat memory."
        ),
        command_shape=(
            "payload.action is one of start_engagement (name, goal), "
            "get_engagement, list_engagements, get_playbook, update_stage "
            "(stage_key, status?, notes?, append_notes?), park_gate "
            "(gate_key, title, gate_kind, detail), clear_gate (gate_key), "
            "complete_engagement, abandon_engagement. Optional engagement_id "
            "targets a specific plan; omitted, the project's active plan is "
            "used. Stage statuses: pending, in_progress, blocked, done, "
            "skipped. Gate kinds: schema_confirm, package_approval, "
            "branch_merge, operator_input."
        ),
        completion_guidance=(
            "An engagement is complete only when every stage is done or "
            "skipped-with-reason and the handover stage's notes list what was "
            "built, where it lives, and every open gate with what approving "
            "it will cause. Report the punch list of open gates to the "
            "operator in plain language whenever you park one or pause work."
        ),
        cautions=(
            # Verification-before-done and no-goal-drift live in the playbook
            # (operating rules 2 and 4) - the single source of truth the agent
            # fetches first. Only rules needed BEFORE the playbook loads are
            # restated here.
            "Never clear a gate yourself unless you verified the operator "
            "acted (for example the agent task is now approved); gates are "
            "the operator's consent, not a retry knob.",
            "One active engagement per project: continue or abandon the "
            "existing plan rather than starting a parallel one.",
            "When a decision is the person's (an option, an inferred mapping, a "
            "teammate), ask with ask_user instead of guessing. When the data lives in a "
            "system that is not connected yet, call ask_user with kind=connect and its "
            "connector_type, which gives the person a Connect button where they are. "
            "Never answer with directions to the Connections page, and never ask for "
            "secrets in chat.",
        ),
    ),
    BuildControlCapability(
        capability_kind="pipeline",
        label="Agentic pipeline",
        control_tool="pipeline_generate_workflow",
        control_guidance=(
            "Use this when the user wants Lodge to generate a governed workflow "
            "from a plain-language request. A chat attachment plus a request like "
            "'do this every Friday and send it to me' is enough context to draft "
            "a scheduled pipeline that produces the requested Lodge deliverable; "
            "do not ask the operator to restate the subject, output format, or "
            "recipient first. All "
            "external ingestion must use "
            "first-party connector node specs that reference governed connector "
            "configs; create configs from registered connector types when needed. "
            "All external output must use prewritten writeback node "
            "specs. Use agent_nodes for durable Lodge-agent work such as "
            "cited document/report generation. For recurring or broad source "
            "collections, discover source families once and build a scheduled "
            "connector/parser/materialization pipeline; do not use one agent "
            "node as the crawl and enrichment loop. Use custom function source "
            "only for deterministic transforms, where it must define exactly "
            "`def run(context): ...` and only transform workflow inputs/settings "
            "through strict settings/input/output schemas."
        ),
        command_shape=(
            "payload requires at least one connector_nodes[], functions[], "
            "agent_nodes[], or writeback_nodes[] entry and either name or "
            "definition_id. Omit definition_id when creating a new pipeline "
            "for the user's request; pass definition_id only to intentionally "
            "add or replace generated nodes in the active Pipeline "
            "workspace. For narrow existing-node wiring/config repairs, use the "
            "Pipeline control_workflow_automation action='patch_node' "
            "instead of this generate workflow control. Each function needs key, "
            "name, one of source_code or source_code_path, settings_schema, "
            "input_schema, output_schema, "
            "and optional package_requirements. Optional fields: "
            "connector_nodes, functions, agent_nodes, writeback_nodes, triggers, "
            "schedule_cron."
        ),
        completion_guidance=(
            "Confirm the pipeline name, whether its automatic triggers are on "
            "or paused, and any remaining setup in plain operator language. Do "
            "not include internal IDs or version numbers in the normal chat "
            "answer unless the user asks for them."
        ),
        cautions=(
            "An operational/monitoring workflow must be ontology-driven: "
            "ontology_query + transform nodes doing the "
            "detection and proposing governed actions, with agent_nodes only "
            "for genuine judgment steps. A single agent node that 'evaluates "
            "rules and proposes actions' is not acceptable - it bypasses the "
            "governed propose->approve->execute chain.",
            "A recurring source collection must have a persisted source registry "
            "and repeatable connector/parser/materialization path. One scheduled "
            "agent node that discovers, crawls, enriches, and writes all records "
            "is an architecture error: it repeats model work and has no precise "
            "cursor or idempotent resume boundary.",
            "Generated operations cannot call external APIs, read/write files, spawn "
            "processes, access environment variables, import database/cloud clients, "
            "create connectors, or send writebacks directly.",
            "If a required connector is missing credentials, create it anyway "
            "(it persists as a configuration_required placeholder the operator "
            "finishes in connector setup) and surface exactly which credential "
            "is needed - never write ad-hoc ingestion around it. If the "
            "connector type is not registered or requires OAuth, surface that "
            "blocker instead of writing connector code.",
            "Operations with unapproved packages or draft status will not run.",
            "Do not open or overwrite an existing workflow from list_workspaces "
            "unless the user explicitly asked to modify that workflow.",
        ),
    ),
    BuildControlCapability(
        capability_kind="pipeline",
        label="Pipeline orchestration",
        control_tool="pipeline_connector_downstream_transform",
        control_guidance=(
            "Use this when the user wants a transform to run after a connector "
            "sync completes in an existing pipeline, for example after Gmail, "
            "Drive, or Slack data ingests. A connection never syncs on its own: "
            "the pipeline that uses it does."
        ),
        command_shape=(
            "payload requires connector_id, transform_id, and definition_id (the "
            "existing managed pipeline to add the transform to; this control never "
            "creates a pipeline). Optional: published_only=true to require an "
            "approved transform version."
        ),
        completion_guidance=(
            "Confirm the returned managed_pipeline.definition_id, active_version, "
            "and that it includes a connector_completion trigger."
        ),
        cautions=(
            "Do not emulate this with transform cron unless the user explicitly asks for cron.",
            "This control is admin-scoped because it edits governed pipelines.",
        ),
    ),
)


def all_build_control_capabilities() -> tuple[BuildControlCapability, ...]:
    return _CAPABILITIES


def get_build_control_capability(control_tool: str) -> BuildControlCapability | None:
    for capability in _CAPABILITIES:
        if capability.control_tool == control_tool:
            return capability
    return None
