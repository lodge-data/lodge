"""Schema definition for the document workspace control tool."""

from __future__ import annotations

from backend.core.agent._citation_refs import ASSET_REFS_SCHEMA


def document_workspace_tool_schema() -> dict:
    return {
        "name": "control_document_workspace",
        "description": (
            "Drive a document workspace from the chat. Use this when "
            "the user wants to draft, edit, summarize, comment on, "
            "or otherwise modify text in a workspace they keep working "
            "in - never rewrite immutable source document bodies "
            "directly. To produce a standalone deliverable file from an "
            "attached template or project data, use run_python instead "
            "of workspace actions. Actions:\n"
            "- 'list' / 'open' - surface workspaces and open one in "
            "  the right-hand pane\n"
            "- 'create_from_document' - fork a corpus document into "
            "  a new editable workspace (auto-saves a v1 'original' "
            "  snapshot so the user can always restore the source)\n"
            "- 'read_text' - read current materialized_text without "
            "  opening the pane. For immutable chat-uploaded/source "
            "  documents, pass source_document_id without workspace_id "
            "  to read extracted source text; create_from_document is "
            "  required before editing.\n"
            "- 'native_inspect' - inspect a docx-backed workspace as a native "
            "  artifact: paragraphs, tables, text boxes/OOXML text, unresolved "
            "  placeholders, page/render status, and export availability. Use "
            "  this before filling or modifying a styled/template DOCX.\n"
            "- 'native_replace' - apply a batch of literal replacements to the "
            "  actual DOCX package, including text in tables and text boxes "
            "  when represented as OOXML text nodes. Use this for native edits "
            "  to an existing docx-backed workspace where layout must survive; "
            "  to fill an attached template into a deliverable file, use "
            "  run_python instead.\n"
            "- 'render_check' - convert the current DOCX to PDF through the "
            "  document renderer and return page count/status so the agent can "
            "  verify before claiming the deliverable is ready.\n"
            "- 'replace_text' / 'append_text' - write content. replace_text is "
            "  a fallback for net-new/no-template documents where a structured "
            "  Markdown draft is the right source format; do not use it to fill "
            "  a styled DOCX template or prior-output example because it replaces "
            "  the native package. append_text goes through the native editor path "
            "  for small appends to docx-backed workspaces.\n"
            "- 'replace_text_at' - surgical find/replace on a docx-backed "
            "  workspace; preserves all formatting around the match. "
            "  Use this for 'fix paragraph 3' edits instead of "
            "  replace_text (which replaces the whole body).\n"
            "- 'add_inline_comment' - anchor an OOXML comment to a found "
            "  text span on a docx-backed workspace. Distinct from "
            "  'add_comment' which posts to Lodge's workspace-level "
            "  discussion thread.\n"
            "- 'checkpoint' - capture a named version in the history\n"
            "- 'restore' - roll back to a prior version_id\n"
            "- 'list_versions' / 'read_version' - inspect history\n"
            "- 'add_comment' - post a comment / reply (use parent_id "
            "  to reply); body required\n"
            "- 'list_comments' - list all comments on the workspace, "
            "  newest top-level first, with their replies\n"
            "- 'delete_comment' - soft-delete by comment_id; only the "
            "  author or an admin can delete"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": [
                        "list",
                        "open",
                        "create_from_document",
                        "read_text",
                        "native_inspect",
                        "native_replace",
                        "render_check",
                        "replace_text",
                        "append_text",
                        "replace_text_at",
                        "add_inline_comment",
                        "checkpoint",
                        "restore",
                        "list_versions",
                        "read_version",
                        "add_comment",
                        "list_comments",
                        "delete_comment",
                    ],
                },
                "workspace_id": {
                    "type": "string",
                    "description": (
                        "Document workspace UUID. Defaults to the active "
                        "document workspace when available."
                    ),
                },
                "source_document_id": {
                    "type": "string",
                    "description": (
                        "Corpus document UUID used by create_from_document. For "
                        "read_text only, this may be supplied without workspace_id "
                        "to read immutable source-document text."
                    ),
                },
                "name": {
                    "type": "string",
                    "description": (
                        "Optional workspace name when creating from a source document."
                    ),
                },
                "text": {
                    "type": "string",
                    "description": "Replacement or appended text for edit actions.",
                },
                "replacements": {
                    "type": "array",
                    "description": (
                        "Batch replacements for native_replace. Each item is an "
                        "object with find_text and replace_with strings. Literal, "
                        "not regex. The tool refuses a zero-change batch."
                    ),
                    "items": {
                        "type": "object",
                        "properties": {
                            "find_text": {"type": "string"},
                            "replace_with": {"type": "string"},
                        },
                        "required": ["find_text", "replace_with"],
                    },
                },
                "find_text": {
                    "type": "string",
                    "description": (
                        "Substring to search for in 'replace_text_at' and "
                        "'add_inline_comment'. Matched literally (no regex)."
                    ),
                },
                "replace_with": {
                    "type": "string",
                    "description": (
                        "Replacement value for 'replace_text_at'. Empty "
                        "string is allowed (deletes the matched span)."
                    ),
                },
                "anchor_text": {
                    "type": "string",
                    "description": (
                        "Text span the inline comment anchors to. First "
                        "occurrence wins. Used by 'add_inline_comment'."
                    ),
                },
                "label": {
                    "type": "string",
                    "description": "Optional checkpoint label.",
                },
                "version_id": {
                    "type": "string",
                    "description": (
                        "AssetVersion UUID. Required for 'restore' and 'read_version'."
                    ),
                },
                "body": {
                    "type": "string",
                    "description": (
                        "Comment body for 'add_comment'. Plain text or markdown; max 10 KB."
                    ),
                },
                "parent_id": {
                    "type": "string",
                    "description": (
                        "Optional parent comment UUID for 'add_comment' - "
                        "supplies a reply on an existing thread. Depth "
                        "is capped at 1 (no replies-to-replies)."
                    ),
                },
                "comment_id": {
                    "type": "string",
                    "description": (
                        "Comment UUID for 'delete_comment'. Only the author or an admin can delete."
                    ),
                },
                "asset_refs": ASSET_REFS_SCHEMA,
            },
            "required": ["action"],
        },
    }
