"""OpenAI tool schema for transform workspace control."""

from __future__ import annotations

from typing import Any


def build_transform_control_schema() -> dict[str, Any]:
    return {
        "name": "control_transform_workspace",
        "description": (
            "Drive a transform from the chat: open it in the right-hand "
            "workspace pane, create a new transform, read/write source "
            "code, run it (materializes its output asset), schedule it, "
            "and walk version history. Use 'create' for a new transform "
            "definition. Use 'open' when the user wants to view or work "
            "on a specific transform -- this surfaces the live editor. "
            "Use 'read_source' / 'list_versions' / 'read_version' to "
            "inspect the code without opening the pane. Use "
            "'replace_source' / 'append_source' to write new code; "
            "the live Yjs editor is force-resynced on next reconnect "
            "(active editor sessions should reload to see the change). "
            "Use 'run' to execute and report the row count + output "
            "table. Use 'schedule' to set schedule_cron and/or "
            "auto_rerun_on_upstream."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": [
                        "list",
                        "create",
                        "open",
                        "read_source",
                        "replace_source",
                        "append_source",
                        "update_inputs",
                        "run",
                        "schedule",
                        "list_versions",
                        "read_version",
                    ],
                },
                "display_name": {
                    "type": "string",
                    "description": "Required for create. Project-unique transform name.",
                },
                "description": {
                    "type": "string",
                    "description": "Optional create/update description.",
                },
                "kind": {
                    "type": "string",
                    "enum": ["sql", "python"],
                    "description": "Required for create.",
                },
                "transform_id": {
                    "type": "string",
                    "description": (
                        "Transform UUID. Required for every action "
                        "except 'list'. Defaults to the active "
                        "transform when available."
                    ),
                },
                "version_id": {
                    "type": "string",
                    "description": ("AssetVersion UUID. Required for read_version."),
                },
                "source": {
                    "type": "string",
                    "description": (
                        "Source code for create, replace_source, or "
                        "append_source. For replace_source and append_source, "
                        "you may also pass inputs to update source and "
                        "Transform.inputs atomically. SQL transforms go "
                        "through the strict-SELECT validator at run time — "
                        "use SELECT-only with project-prefixed "
                        "table names. Python transforms must define "
                        "exactly `def transform(inputs): ...`, must "
                        "return a pandas DataFrame, and must read "
                        'upstream DataFrames with `inputs["name"]`; '
                        "do not define one positional argument per input. "
                        "They must also return a __lodge_row_sources column: for each "
                        "output row, a JSON list of the input rows it was built from, "
                        '[{"input": "name", "row_id": row["__row_id"]}]. Without it no '
                        "value can be traced to its source and the result carries a warning."
                    ),
                },
                "inputs": {
                    "type": "array",
                    "items": {"type": "object"},
                    "description": (
                        "Optional Transform.inputs array for create, "
                        "replace_source, append_source, or update_inputs. "
                        "Python inputs must include name. "
                        "Use document query inputs to feed connector-produced "
                        "documents into SQL/Python transforms: "
                        "{'kind':'document','mode':'query','name':'gmail_docs',"
                        "'where':{'connector_id':'<connector uuid>'}}. "
                        "The backend resolves these queries before execution; "
                        "Python transforms receive pandas DataFrames keyed by name, "
                        "and SQL can SELECT from the name as a table alias. "
                        "For Python source, always use `def transform(inputs):` "
                        "and access these named frames through the inputs dict "
                        '(for example, `contacts = inputs["contacts"]`). '
                        "Document DataFrames include id, document_id, title, "
                        "source_path, connector_id, content, text, and metadata_json."
                    ),
                },
                "schedule_cron": {
                    "type": ["string", "null"],
                    "description": (
                        "Cron expression for create/schedule. Use null "
                        "with action=schedule to clear an existing cron."
                    ),
                },
                "auto_rerun_on_upstream": {
                    "type": "boolean",
                    "description": ("Whether upstream materializations should trigger reruns."),
                },
                "open": {
                    "type": "boolean",
                    "description": (
                        "For create, return a command to open the new transform. Defaults true."
                    ),
                },
            },
            "required": ["action"],
        },
    }
