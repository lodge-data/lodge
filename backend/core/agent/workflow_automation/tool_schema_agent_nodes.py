"""JSON schema for Automation Builder autonomous agent task nodes."""

from __future__ import annotations

from backend.core.agent.workflow_automation.tool_schema_helpers import (
    _dependencies_schema,
    _static_input_assets_schema,
)


def _agent_nodes_schema() -> dict:
    return {
        "type": "array",
        "description": (
            "Autonomous Lodge agent task nodes. Use these when the workflow step "
            "should run the Lodge agent itself with a durable goal, tools, "
            "attachments/context, and stop condition. These nodes belong in the "
            "same managed-pipeline DAG as connectors, deterministic functions, "
            "and writebacks; do not model them as separate scheduled chats. "
            "They are not a substitute for a recurring ingestion pipeline: for a "
            "broad or scheduled collection, the current authoring run must discover "
            "sources, verify the traversal/mapping, and persist a source registry "
            "before generate_workflow; do not put that discovery agent in the "
            "recurring graph. Let connector/parser/materialization nodes fetch and "
            "upsert on schedule. Use an agent only when deterministic "
            "code cannot meet the quality bar for semantic judgment, identity "
            "interpretation, or variable prose. Keep that step bounded to the "
            "unstructured exception; it must not own polling, cursors, or the full "
            "collection loop."
        ),
        "items": {
            "type": "object",
            "properties": {
                "key": {"type": "string"},
                "node_key": {"type": "string"},
                "name": {"type": "string"},
                "description": {"type": "string"},
                "goal_prompt": {
                    "type": "string",
                    "description": (
                        "A complete, self-contained operating instruction the "
                        "agent runs on EVERY scheduled execution with no chat "
                        "history. Do NOT just echo the operator's short request - "
                        "author the durable working prompt yourself by expanding "
                        "it into concrete steps a fresh agent can follow unattended. "
                        "Name the input/template asset and the exact transformation "
                        "(e.g. 'fill out the attached docx, "
                        "preserving its existing structure, headings, tables, and "
                        "styling'); state which project data/evidence to pull values "
                        "from; specify a code-first approach using the run_python "
                        "tool (inspect the real input files staged under inputs/ "
                        "and write code - python-docx for .docx, openpyxl for "
                        ".xlsx, render+verify for .pdf); and end with how to finish "
                        "(re-open and validate the output in code, then run_python "
                        "action=deliver_file with filename and content type). "
                        "The goal_prompt must also state that every figure or "
                        "factual value comes from tool-retrieved project data and "
                        "that the run stops and reports a concrete blocker instead "
                        "of fabricating, estimating, or substituting placeholder "
                        "values when a data source is unavailable or a query fails. "
                        "Structure the requirements per data source, fusing each "
                        "source's body analysis and its appendix rows into one "
                        "inseparable requirement; never split the goal into PARTs "
                        "or phases the agent can deprioritize. Include a HARD "
                        "COMPLETION RULE: before marking the goal complete, the "
                        "agent must measure the assembled document in code - count "
                        "its table rows against every exported row total and its "
                        "section word counts against the stated word floors - and "
                        "keep working until every measure passes; explicitly ban "
                        ".head(), .sample(), and any top-N subset of exported "
                        "rows. State the sandbox facts the agent relies on: staged "
                        "templates and exports are files under inputs/; open a "
                        "staged template with Document('inputs/<name>'), never a "
                        "bare Document(); every run_python call passes action "
                        "explicitly. "
                        "Keep schedule, "
                        "delivery, citation, and provenance defaults in triggers, "
                        "node config, and output_contract - but the goal_prompt "
                        "itself must fully specify the work so the step produces the "
                        "deliverable on its own."
                    ),
                },
                "tool_policy": {
                    "type": "object",
                    "description": (
                        "Optional tool policy. When current public-"
                        "web evidence is necessary and governed project assets do "
                        "not answer the question, use the discoverable Firecrawl "
                        "tools: search before scraping, scrape only promising "
                        "official sources, and preserve source URLs. Firecrawl is "
                        "research infrastructure, not identity resolution, email "
                        "discovery, or the system of record; materialize accepted "
                        "facts through governed ontology/operation nodes. For "
                        "schema-driven extraction when a configured Firecrawl "
                        "connector reports recommended_execution='agent_task', the "
                        "goal_prompt must paginate firecrawl_extract calls with "
                        "source_next_offset until source_truncated=false, sending the "
                        "complete records from each prior source_markdown_chunk as "
                        "chunk_records so Lodge checkpoints them across compaction. It "
                        "must then validate_checkpointed, page validated_records until "
                        "validated_records_truncated=false, and materialize only those "
                        "validated records."
                    ),
                },
                "settings": {
                    "type": "object",
                    "description": "Node settings passed into the agent run prompt.",
                },
                "input_schema": {
                    "description": "List of expected context assets or fields.",
                    "oneOf": [
                        {"type": "array", "items": {"type": "object"}},
                        {"type": "object"},
                        {"type": "string"},
                    ],
                },
                "input_assets": _static_input_assets_schema(
                    "Optional static Lodge assets hydrated directly into the "
                    "agent task on every run. Every entry must use asset_id "
                    "(never id) plus asset_kind. Use this to let an agent read "
                    "an existing DataTable directly; do not add a passthrough "
                    "function that emits a duplicate table merely to provide "
                    "agent input."
                ),
                "output_contract": {
                    "type": "object",
                    "description": (
                        "The expected deliverables, artifacts, evidence, or "
                        "verification criteria for the agent task. "
                        "acceptance_criteria is exclusively a DOCX structural "
                        "gate. Never use it for DataTables, ontology writes, "
                        "operational objects, or action-only tasks; use an empty "
                        "list and a deterministic downstream validation function "
                        "for those outputs. When the goal_prompt describes a "
                        "multi-section DOCX report, you MUST set asset_kind='file' and "
                        "also emit acceptance_criteria matching the goal's stated "
                        "sections: these are machine-checked against the delivered "
                        "DOCX after every run and the run fails if any criterion "
                        "is unmet, so prose criteria in the goal_prompt alone are "
                        "not enforceable."
                    ),
                    "properties": {
                        "acceptance_criteria": {
                            "type": "array",
                            "description": (
                                "DOCX-only structured checks evaluated against "
                                "delivered DOCX bytes. Non-empty criteria require "
                                "output_contract.asset_kind to be file, document, "
                                "or document_workspace. For tables, ontology, or "
                                "actions, emit [] and put measurable checks in a "
                                "deterministic validation function. For DOCX, "
                                "author one required_section "
                                "per section the goal names (including appendices), "
                                "plus table/citation/narrative floors the goal "
                                "states. Each criterion targets a section by "
                                "exactly one of: section (literal heading text, "
                                "case-insensitive substring of a Title/Heading-"
                                "styled paragraph) or section_regex (case-"
                                "insensitive regex over heading text). Kinds: "
                                "required_section - the heading must exist in the "
                                "delivered DOCX; "
                                "min_table_rows_for_section (min_rows >= 1) - "
                                "tables inside the section, subsections included, "
                                "must total at least min_rows rows; "
                                "requires_citation_markers (min_count >= 1, "
                                "optional pattern regex) - the section's narrative "
                                "and table text must contain at least min_count "
                                "citation markers; the default pattern matches "
                                "'Source:' labels and bracketed references like "
                                "[1] or [FDA Guidance, 2026]; "
                                "min_word_count_for_section (min_words >= 1) - "
                                "the section's narrative paragraphs must total at "
                                "least min_words words, table cell text excluded, "
                                "so a table-only section cannot pass as analysis. "
                                "Unknown kinds or malformed criteria are rejected "
                                "at generation time with a repairable error."
                            ),
                            "items": {
                                "type": "object",
                                "properties": {
                                    "kind": {
                                        "type": "string",
                                        "enum": [
                                            "required_section",
                                            "min_table_rows_for_section",
                                            "requires_citation_markers",
                                            "min_word_count_for_section",
                                        ],
                                    },
                                    "section": {"type": "string"},
                                    "section_regex": {"type": "string"},
                                    "min_rows": {"type": "integer", "minimum": 1},
                                    "min_count": {"type": "integer", "minimum": 1},
                                    "min_words": {"type": "integer", "minimum": 1},
                                    "pattern": {"type": "string"},
                                },
                                "required": ["kind"],
                            },
                        }
                    },
                },
                "stop_condition": {
                    "type": "string",
                    "description": (
                        "Concrete completion rule, for example 'all report "
                        "sections are filled and cited, then publish a draft'."
                    ),
                },
                "dependencies": _dependencies_schema(
                    "Optional agent-node dependencies as node keys, function keys, "
                    "or dependency objects."
                ),
            },
            "required": ["name", "goal_prompt"],
        },
    }
