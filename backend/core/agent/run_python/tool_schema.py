"""Tool schema for ``run_python`` — extracted to keep tool.py focused.

The schema is the agent-facing contract for every action the session
supports (run, stage_query, verify_document, convert_document,
plan_deliverable, deliver_file); behavior lives in the sibling modules.
"""

from __future__ import annotations

from typing import Any


def run_python_schema(*, max_stage_query_rows: int) -> dict[str, Any]:
    return {
        "name": "run_python",
        "description": (
            "Run Python in a sandboxed session to produce any file artifact, "
            "or SEE an attachment: action=inspect_file renders a staged "
            "image, PDF, or Office file to page images returned to you. "
            "Attached conversation files are staged "
            "as real files under inputs/. The working directory persists "
            "between calls, so iterate: run code, read the error, fix, "
            "re-run. Write results under outputs/. Use install_packages with "
            "Python package requirements when additional libraries are needed; "
            "the resulting environment is available in later runs. "
            "Built-in imports include: "
            "pandas, numpy, openpyxl, python-docx, pypdf, PIL, bs4, yaml, "
            "lxml, and safe stdlib (json, csv, io, re, zipfile, glob, "
            "datetime, ...). No network, no os/subprocess/sys; open() is "
            "restricted to the working directory. Use inspect_file before "
            "any task that depends on "
            "how a source looks (recreating, matching, or describing its "
            "design); extracted text does not show layout. For a .docx "
            "deliverable, "
            "call action=verify_document to render it to page images and get "
            "a structural report (leftover placeholders, empty cells); fix any "
            "gaps and re-verify until clean. Then publish with "
            "action=deliver_file so the operator gets a downloadable asset. "
            "Delivering a filename already delivered in this conversation "
            "revises that deliverable in place (same asset id, version "
            "bumped, links stay valid); set deliver_as_new=true to force a "
            "separate new asset instead. "
            "Use action=stage_query to export a read-only query over project "
            "tables or graph relations to a CSV in "
            f"inputs/ for use from code (up to {max_stage_query_rows:,} "
            "rows per export; check the truncated flag and paginate with "
            "ORDER BY + OFFSET when a table is larger). Long Python stdout "
            "returns a continue_with call; follow it until page.next_offset is "
            "absent before claiming you saw the complete output. Use "
            "action=read_text to page a UTF-8 session file without printing it."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": [
                        "run",
                        "install_packages",
                        "list_files",
                        "read_text",
                        "stage_query",
                        "inspect_file",
                        "verify_document",
                        "convert_document",
                        "plan_deliverable",
                        "mark_section_drafted",
                        "deliver_file",
                        "deliver_table",
                    ],
                    "description": (
                        "Always pass action explicitly. When omitted it is "
                        "inferred from the payload: code -> run, "
                        "sql -> stage_query, path -> deliver_file. Use "
                        "inspect_file to look at a staged input (PDF, image, "
                        "docx/pptx/xlsx) as rendered page images instead of "
                        "extracted text. Use "
                        "verify_document to render a .docx to page images for "
                        "visual review before delivering, and convert_document "
                        "to export a document to pdf/html/txt. Use deliver_table "
                        "to persist a computed CSV (path=) as a governed project "
                        "DataTable — the bridge for landing a graph-derived "
                        "computation as governed data: deliver_table it, then map "
                        "the returned DataTable into an operational object type "
                        "via tabular ontology ingest so the values become "
                        "governed operational facts."
                    ),
                },
                "code": {
                    "type": "string",
                    "description": "Python source to execute (action=run).",
                },
                "requirements": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Python package requirements to add to this session.",
                },
                "sql": {
                    "type": "string",
                    "description": (
                        "SELECT over project tables or graph relations to export "
                        "(action=stage_query)."
                    ),
                },
                "filename": {
                    "type": "string",
                    "description": (
                        "CSV filename for the staged query result, "
                        "for example trials.csv (action=stage_query)."
                    ),
                },
                "path": {
                    "type": "string",
                    "description": (
                        "Session-relative file, for example "
                        "outputs/report.docx (action=deliver_file or "
                        "action=verify_document), or inputs/source.pdf "
                        "(action=inspect_file), or a UTF-8 file to page "
                        "(action=read_text)."
                    ),
                },
                "output_ref": {
                    "type": "string",
                    "description": (
                        "Opaque captured-stdout reference from a prior run_python "
                        "continue_with call (action=read_text)."
                    ),
                },
                "text_offset": {
                    "type": "integer",
                    "minimum": 0,
                    "description": "Character offset for action=read_text; defaults to 0.",
                },
                "text_limit": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 3000,
                    "description": ("Characters returned by action=read_text; defaults to 1500."),
                },
                "from_page": {
                    "type": "integer",
                    "description": (
                        "1-based first page to render (action=inspect_file); "
                        "defaults to 1. Four pages come back per call, so page "
                        "through a longer source with from_page=5, 9, ... The "
                        "result reports total_pages and whether more remain."
                    ),
                },
                "display_name": {
                    "type": "string",
                    "description": (
                        "Human-facing asset title (action=deliver_file); the "
                        "DataTable name (action=deliver_table) -- reuse the same "
                        "name to refresh an existing table in place."
                    ),
                },
                "summary": {
                    "type": "string",
                    "description": (
                        "One-sentence summary (action=deliver_file), or the "
                        "section digest — key claims and terminology the "
                        "section establishes, 30-500 chars "
                        "(action=mark_section_drafted)."
                    ),
                },
                "section_title": {
                    "type": "string",
                    "description": (
                        "Exact title of the planned section just written into "
                        "the deliverable file (action=mark_section_drafted). "
                        "Mark each section right after appending it; the mark "
                        "is refused if the file has not changed since the "
                        "last one."
                    ),
                },
                "text": {
                    "type": "string",
                    "description": (
                        "Optional extracted text for search and preview (action=deliver_file)."
                    ),
                },
                "content_type": {
                    "type": "string",
                    "description": (
                        "MIME type override; guessed from the filename when "
                        "omitted (action=deliver_file)."
                    ),
                },
                "role": {
                    "type": "string",
                    "description": (
                        "Typed output role such as generated_report "
                        "(action=deliver_file) or campaign_drafts "
                        "(action=deliver_table). Required when the table feeds "
                        "a downstream workflow action."
                    ),
                },
                "deliver_as_new": {
                    "type": "boolean",
                    "description": (
                        "Force a brand-new asset even when the filename "
                        "matches a deliverable already produced in this "
                        "conversation (action=deliver_file). Default false: "
                        "a matching filename revises the existing "
                        "deliverable in place as a new version. Never use "
                        "this to ship a revision under a new name — when "
                        "the user asks you to revise, expand, or fix an "
                        "existing deliverable, re-deliver under the SAME "
                        "filename instead."
                    ),
                },
                "to_format": {
                    "type": "string",
                    "enum": ["pdf", "html", "txt", "odt", "docx"],
                    "description": "Target format (action=convert_document).",
                },
                "sections": {
                    "type": "array",
                    "description": (
                        "Sectioned outline for a document deliverable "
                        "(action=plan_deliverable): one entry per section "
                        "with the project document ids it will draw from. "
                        "Required before drafting any length-targeted or "
                        "research-heavy document; delivery is refused while "
                        "declared sources remain unread."
                    ),
                    "items": {
                        "type": "object",
                        "properties": {
                            "title": {"type": "string"},
                            "source_document_ids": {
                                "type": "array",
                                "items": {"type": "string"},
                            },
                        },
                        "required": ["title"],
                    },
                },
                "target_pages": {
                    "type": "integer",
                    "description": (
                        "The user's page target for the deliverable, when "
                        "they stated one (action=plan_deliverable)."
                    ),
                },
                "source_refs": {
                    "type": "array",
                    "description": (
                        "Optional upstream evidence for a computed DataTable "
                        "(action=deliver_table): the governed graph/tables the "
                        "rows were aggregated from, so the persisted facts trace "
                        "back to their source. The generated-from lineage is "
                        "recorded automatically, so this is not required to "
                        "persist a table -- pass it to enrich provenance. Each "
                        'ref is {"kind": "datatable|network_graph_projection|'
                        'document|entity", "id": "<asset uuid>"}.'
                    ),
                    "items": {
                        "type": "object",
                        "properties": {
                            "kind": {"type": "string"},
                            "id": {"type": "string"},
                        },
                        "required": ["kind", "id"],
                    },
                },
            },
            "required": ["action"],
        },
    }
