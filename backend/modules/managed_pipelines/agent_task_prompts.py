"""Prompt and configuration helpers for managed-pipeline agent tasks."""

from __future__ import annotations

import json
from typing import Any

from backend.models.automation import WorkflowAgentTask
from backend.models.pipelines.runs import ManagedPipelineRunNode
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines.agent_task_outputs_datatable import (
    _output_contract_prefers_datatable,
)
from backend.modules.managed_pipelines.service import ManagedPipelineValidationError


def settings_from_config(config: dict[str, Any]) -> dict[str, Any]:
    raw = config.get("settings")
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ManagedPipelineValidationError("agent task settings must be an object")
    return raw


def agent_question(
    *,
    task: WorkflowAgentTask,
    settings: dict[str, Any],
    inputs: list[dict[str, Any]],
    run_node: ManagedPipelineRunNode,
    project: Project,
    downstream_row_contracts: list[dict[str, Any]] | None = None,
    output_role: str | None = None,
) -> str:
    payload = {
        "project_id": str(project.id),
        "managed_pipeline_run_node_id": str(run_node.id),
        "node_key": run_node.node_key,
        "settings": settings,
        "input_assets": summarize_inputs(inputs),
        "output_contract": task.output_contract or {},
        "output_role": output_role,
        "stop_condition": task.stop_condition,
        "downstream_row_contracts": downstream_row_contracts or [],
    }
    downstream_instructions = _downstream_row_contract_instructions(downstream_row_contracts or [])
    delivery_instructions = _contract_delivery_instructions(
        task.output_contract or {},
        output_role=output_role,
    )
    return (
        "Perform this pipeline run through Lodge tools.\n\n"
        "Run this as the scheduled pipeline step now. Do not create, modify, "
        "or open another pipeline unless the goal explicitly asks you "
        "to design a pipeline. Use the attached/input assets as the template, "
        "example, and evidence for this run.\n\n"
        f"Goal:\n{task.goal_prompt.strip()}\n\n"
        f"{OUTPUT_INSTRUCTIONS}\n\n"
        f"{downstream_instructions}\n\n"
        f"{delivery_instructions}\n\n"
        "Pipeline context JSON:\n"
        f"{json.dumps(payload, indent=2, sort_keys=True)}"
    )


OUTPUT_INSTRUCTIONS = (
    "Output requirement: identify the concrete Lodge deliverable from the "
    "operator request, workflow inputs, settings, project evidence, and output "
    "contract. If an attached/input file is a template, example, prior output, "
    "filing, workbook, form, schema, or dataset, follow the relevant structure "
    "and professional conventions. If no template exists, infer the appropriate "
    "artifact type, structure, schema, workspace output, table, document, "
    "analysis, notification, or other Lodge output from the task context. "
    "Use the available Lodge tools, code execution, and artifact/materialization "
    "controls to create or update whatever artifact the deliverable requires, "
    "or whatever other output the task calls for. "
    "Ontology objects are first-class governed outputs, not files: when the "
    "goal asks for entities, relationships, object states, or governed "
    "operations, create them with the ontology tools. Use query_ontology to "
    "discover existing entities, types, and each entity's available "
    "operations (include_operations=true), then propose_ontology_operation "
    "and control_ontology_operation to propose, approve, and execute the "
    "governed operation whose effects create the entities and relationships "
    "or move the states the goal names. propose_ontology_operation requires "
    "source_refs evidence citations — a JSON array where each ref is "
    '{"kind": "<asset kind>", "id": "<asset uuid>"} naming an asset you '
    "actually retrieved this run (query_ontology entities, documents, "
    "datatables); proposals without resolvable evidence are rejected. "
    "Never deliver a JSON, CSV, or other "
    "file named like the requested entities as a substitute for creating the "
    "actual ontology objects. Produce exactly the deliverable the goal calls "
    "for and nothing extra: when the goal is a file, report, document, table, "
    "or workspace, produce that; when the goal is to create governed ontology "
    "objects, those objects ARE the delivered output and the run records each "
    "executed operation as an output automatically, so do not also add a "
    "redundant summary or run-output file restating what you created ('output "
    "them' means create the objects, not write a file about them). "
    "Do not create, open, or mutate operator-facing workspaces just to perform "
    "under-the-hood pipeline work; create or update a workspace only when the "
    "requested deliverable is itself an operator-facing workspace. "
    "Prefer code-first artifact production for pipeline work: use the "
    "run_python tool to inspect the real input files staged under inputs/, "
    "write the Python/SQL or other approved code needed to generate the "
    "exact desired output, validate the result by re-opening it in code, "
    "and publish it with the matching run_python delivery action: "
    "deliver_table for a governed DataTable contract, or deliver_file with "
    "filename and content type for a file contract. "
    "The run_python sandbox only allows the import roots listed in the tool "
    "schema. Do not import os, pathlib, subprocess, sys, database clients, "
    "cloud clients, or local filesystem-control modules. Use plain relative "
    "path strings such as 'inputs/table.csv' and 'outputs/result.csv' with "
    "allowed libraries like pandas, csv, json, io, base64, openpyxl, docx, "
    "pptx, pypdf, and zipfile. "
    "For document-like deliverables, treat any attached/input DOCX, PDF, "
    "workbook, form, filing, prior output, or example as a native artifact "
    "or evidence object first. Use code and approved file libraries to read, "
    "modify, create, render, compare, and verify native files directly when "
    "that is the clearest way to produce the requested artifact. Do not flatten "
    "a styled DOCX/template/workbook/PDF into Markdown or plain text unless "
    "the operator asked for text or no native artifact path is available. "
    "Use an operator-facing workspace only when the requested deliverable is "
    "itself a workspace for review, editing, analysis, or repeated operation. "
    "For every deliverable type, use the tool loop the format needs: inspect "
    "the real inputs, create or edit the native output, validate/render/test "
    "it, then materialize/export the completed artifact. When a deliverable "
    "skill is available for the format (see the skills index), call load_skill "
    "first and follow its playbook and helper library. For a document (.docx) "
    "deliverable you MUST render-verify it with run_python "
    "action=verify_document and inspect the rendered pages before "
    "deliver_file — a document delivered without a verify pass fails the "
    "completion check. "
    "Produce the complete deliverable the business task warrants; do not pad, "
    "do not fabricate, do not leave placeholders, and do not stop just because "
    "a shallow draft exists. When the goal states a scale target (page count, "
    "section coverage, per-item detail such as one section per study or per "
    "signal), treat it as a hard acceptance criterion: export the FULL "
    "underlying datasets. If a tool returns a truncated flag, do not treat "
    "the partial result as acceptable; page with deterministic ORDER BY + "
    "OFFSET until complete, or use a full-file/table reference when the "
    "runtime provides one. Generate the scaled sections programmatically by looping over "
    "every exported row, and then MEASURE the finished artifact in code "
    "(word/paragraph/section counts, items covered versus rows exported) "
    "before delivering. If the measured artifact misses the stated scale or "
    "coverage, keep expanding it with real data and re-measure; deliver only "
    "when the acceptance criteria are met or a concrete data blocker makes "
    "them impossible, and report that blocker explicitly. "
    "Declaring blocked-on-missing-data is a strong claim that requires "
    "exhausting retrieval first: start with search_project_assets (the "
    "graph-augmented search across every asset kind — its searches feed "
    "the run's coverage record), page through list_documents to the REAL "
    "reported total (keep paging with offset until every title has been "
    "seen), open and read the documents whose titles look relevant instead "
    "of judging from search snippets, try several search phrasings "
    "including bare entity names, and check the project tables. When "
    "filling a template, search hits from the template/example file itself "
    "are not evidence — exclude it and read the other documents. Block only "
    "after that sweep truly comes up empty, and name what you searched in "
    "the blocker note. "
    "Track completion with the goal tools: call create_goal at the start, "
    "keep the goal active while any stated coverage, scale, or measurement "
    "criterion from the goal is unmet, and treat your own intermediate "
    "measurements as the completion test — never finish the run or mark "
    "the goal complete while those measurements show the target unmet. "
    "Delivering a file is not completion by itself; completion means the "
    "measured artifact satisfies the goal's stated coverage and the output "
    "contract. Call update_goal status='complete' only after the final "
    "measurement pass confirms every stated criterion, or update_goal "
    "status='blocked' naming the concrete blocker. "
    "When the target artifact is large (hundreds of pages or tens of "
    "megabytes), assemble it incrementally: build the document "
    "section-by-section across multiple code-execution calls, appending "
    "each pass to one working file in the session directory, and verify "
    "the intermediate state in code between passes (re-open the working "
    "file and check its section, paragraph, or size counts) before "
    "writing the next section. Never attempt to generate the whole large "
    "document in a single call; deliver the finished file once, at the "
    "end, after the final measurement pass. "
    "Cite factual claims and preserve provenance when "
    "the deliverable contains factual or evidence-derived content. "
    "Every factual or numeric value in the deliverable must come from "
    "tool-retrieved project data in this run. If a required data source is "
    "unavailable or a data query fails, stop and report the concrete blocker "
    "(update_goal status='blocked' for goal-tracked work) instead of "
    "inventing, estimating, or substituting placeholder values; leave an "
    "explicit 'DATA UNAVAILABLE: <reason>' marker in a template only when "
    "the operator asked for a partial draft."
)


def _contract_delivery_instructions(
    output_contract: dict[str, Any],
    *,
    output_role: str | None = None,
) -> str:
    serialized = json.dumps(output_contract, sort_keys=True).lower()
    network_update = output_contract.get("requires_network_update") is True
    wants_datatable = _output_contract_prefers_datatable(output_contract)
    wants_table = any(
        token in serialized
        for token in (
            '"asset_kind": "datatable"',
            "datatable",
            "table",
            "spreadsheet",
            ".csv",
            "csv",
            "xlsx",
        )
    )
    network_update_instruction = (
        "Network workspace update requirement: this output contract requires a "
        "real Lodge network workspace update, not only a written report. Resolve "
        "existing project entity IDs for the entity mentions the task extracts, "
        "across every entity type the output contract names, using project "
        "search/SQL. Then call "
        "update_network_workspace with the verified entity IDs, a workspace name, "
        "and a short audit summary. Do not invent entities; include unresolved "
        "mentions in the manifest. Only after update_network_workspace succeeds "
        "should you deliver the extraction/update manifest and mark the goal "
        "complete."
    )
    if wants_datatable:
        role = (output_role or "").strip()
        role_argument = f", role={role!r}" if role else ""
        table_instruction = (
            "DataTable delivery requirement: this contract requires a governed "
            "Lodge DataTable, not a package file. Create the completed CSV or "
            "Excel working file in run_python, reopen it in code to validate row "
            "count, columns, and required coverage, then call run_python with "
            f"action='deliver_table', path=<working path>, "
            f"display_name=<durable table name>{role_argument}, summary=<short "
            "audit summary>, and source_refs=<retrieved evidence refs>. Do not "
            "call deliver_file for this output and do not create a redundant "
            "package artifact. The DataTable returned by deliver_table is the "
            "durable pipeline deliverable."
        )
        if output_contract.get("no_truncation") is True:
            table_instruction += _no_truncation_table_instruction()
        if network_update:
            return f"{network_update_instruction}\n\n{table_instruction}"
        return table_instruction
    if wants_table:
        table_instruction = (
            "Tabular file delivery requirement: when the output contract asks "
            "for a CSV, XLSX, spreadsheet, or inspectable table/text file rather "
            "than a governed DataTable, writing a file under outputs/ is not "
            "enough and describing "
            "the path in the final answer is not enough. Create the completed "
            "table file in run_python, reopen it in code to validate row count, "
            "columns, and required coverage, then call run_python with "
            "action='deliver_file' for the final CSV/XLSX/JSON file before "
            "marking the goal complete. The pipeline runtime only sees a "
            "materialized deliverable after deliver_file returns a File asset."
        )
        if output_contract.get("no_truncation") is True:
            table_instruction += _no_truncation_table_instruction()
        if network_update:
            return f"{network_update_instruction}\n\n{table_instruction}"
        return table_instruction
    if network_update:
        return (
            f"{network_update_instruction}\n\n"
            "Delivery requirement: after updating the network workspace and "
            "validating the requested artifact, materialize the manifest with "
            "the appropriate Lodge delivery tool before marking the goal "
            "complete. A final chat summary alone is not a deliverable."
        )
    return (
        "Delivery requirement: after creating and validating the requested "
        "artifact, materialize it with the appropriate Lodge delivery tool "
        "before marking the goal complete. A final chat summary alone is not a "
        "deliverable."
    )


def _no_truncation_table_instruction() -> str:
    return (
        " This contract is marked no_truncation: validate and deliver "
        "coverage for the full selected input table. If inputs include "
        "both an inventory/list CSV and a connector_passthrough_datatable "
        "CSV, process the connector_passthrough_datatable rows as the "
        "source records; do not validate the inventory/list rows as a "
        "stand-in for the actual table."
    )


def _downstream_row_contract_instructions(contracts: list[dict[str, Any]]) -> str:
    if not contracts:
        return (
            "Downstream handoff: no downstream typed row contract is declared for this agent step."
        )
    roles = sorted(
        {
            str(contract.get("input_role") or "").strip()
            for contract in contracts
            if str(contract.get("input_role") or "").strip()
        }
    )
    role_instruction = (
        f"role={roles[0]!r}"
        if len(roles) == 1
        else f"the matching contract role ({', '.join(repr(role) for role in roles)})"
    )
    return (
        "Downstream action handoff requirement: this agent step feeds one or more "
        "governed action nodes. You must provide their exact typed input rows; a "
        "chat summary is not a handoff. If you create governed objects that these "
        "actions target, also emit rows naming those object UUIDs and the exact "
        "parameter objects below. Materialize the handoff as CSV or JSON with "
        f"run_python action='deliver_file' and {role_instruction}. The pipeline "
        "runtime will parse that delivered file into typed rows for the next "
        "agent or downstream action node. In CSV, fields whose values are "
        "objects or arrays must be encoded as JSON strings. If a contract includes "
        "row_filter, rows that do not match that filter may be included for audit "
        "or skipped-row reporting, but only matching rows are actionable and must "
        "satisfy the action's required fields. Every target id field "
        "must be an existing or newly created operational object UUID of the "
        "operation target type unless the contract includes create_target; for "
        "create_target contracts, preserve the named stable identity field from "
        "upstream on every row and let only the downstream action node create the "
        "operational object UUID. You may filter or enrich upstream rows, but must "
        "not add, replace, or duplicate identities. If you cannot produce a "
        "required UUID, object name, identity, or parameter object from evidence, "
        "block with the concrete reason instead of emitting a malformed row. "
        "Operation mutation tools are removed for this step. Do not propose or "
        "execute the downstream action yourself; emit only the typed rows it "
        "consumes.\n\n"
        "Downstream row contracts JSON:\n"
        f"{json.dumps(contracts, indent=2, sort_keys=True)}"
    )


def summarize_inputs(inputs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    summaries: list[dict[str, Any]] = []
    for item in inputs:
        summary = {
            "upstream_node_key": item.get("upstream_node_key"),
            "asset_kind": item.get("asset_kind"),
            "asset_id": item.get("asset_id"),
            "role": item.get("role"),
            "display_name": item.get("display_name"),
            "filename": item.get("filename"),
            "content_type": item.get("content_type"),
            "size_bytes": item.get("size_bytes"),
            "mime_type": item.get("mime_type"),
            "processing_status": item.get("processing_status"),
            "chunk_count": item.get("chunk_count"),
            "has_original_blob": item.get("has_original_blob"),
            "read_hint": item.get("read_hint"),
            "use_for": item.get("use_for"),
        }
        rows = item.get("rows")
        if isinstance(rows, list):
            summary["row_count"] = item.get("row_count", len(rows))
            summary["row_delivery"] = (
                "Rows are hydrated in full for deterministic runtime code. "
                "Only a small preview is shown here to keep the agent prompt bounded. "
                "The full row set is attached to this run and staged as a CSV file "
                "under inputs/ when run_python list_files or run_python run is used."
            )
            summary["preview_rows"] = rows[:10]
            summary["columns"] = item.get("columns")
        elif item.get("asset_kind") in {"file", "document"} and item.get("has_original_blob"):
            filename = item.get("filename") or item.get("display_name") or "attached_input"
            summary["file_delivery"] = (
                "This input is attached to the run conversation and is staged as a "
                f"real file under inputs/ when run_python list_files or run_python "
                f"run is used. Start with run_python action=list_files, then open "
                f"the staged inputs file matching {filename!r} with the appropriate "
                "native library."
            )
        summaries.append({key: value for key, value in summary.items() if value is not None})
    return summaries


__all__ = [
    "OUTPUT_INSTRUCTIONS",
    "agent_question",
    "settings_from_config",
    "summarize_inputs",
]
