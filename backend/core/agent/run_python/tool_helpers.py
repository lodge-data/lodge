"""Pure input and result helpers for the ``run_python`` tool."""

from __future__ import annotations

from typing import Any


def resolve_action(tool_input: dict[str, Any]) -> str:
    """Resolve an explicit action or infer it from its unique payload field.

    Sections and ``from_page`` outrank ``path`` because those actions also name
    a file; treating their path as an inferred delivery would publish a source
    attachment instead of planning or inspecting it.
    """

    action = str(tool_input.get("action") or "").strip()
    if action:
        return action
    if isinstance(tool_input.get("sections"), list):
        return "plan_deliverable"
    if str(tool_input.get("section_title") or "").strip():
        return "mark_section_drafted"
    if tool_input.get("from_page") is not None:
        return "inspect_file"
    for field, default in (
        ("code", "run"),
        ("sql", "stage_query"),
        ("path", "deliver_file"),
    ):
        if str(tool_input.get(field) or "").strip():
            return default
    return ""


def format_run_error(error: dict[str, Any]) -> str:
    parts = [f"{error.get('type', 'Error')}: {error.get('message', '')}".strip()]
    for frame in (error.get("frames") or [])[-3:]:
        parts.append(f"  line {frame.get('lineno')}: {frame.get('line') or ''}")
    return "\n".join(parts)


def run_summary(created: list[dict[str, Any]], changed: list[dict[str, Any]]) -> str:
    if not created and not changed:
        return "Code ran successfully."
    pieces = []
    if created:
        pieces.append("created " + ", ".join(item["path"] for item in created[:5]))
    if changed:
        pieces.append("updated " + ", ".join(item["path"] for item in changed[:5]))
    return "Code ran successfully; " + "; ".join(pieces) + "."


def column_names(columns: Any, rows: list[Any]) -> list[str]:
    names: list[str] = []
    if isinstance(columns, list):
        for column in columns:
            if isinstance(column, dict) and column.get("name"):
                names.append(str(column["name"]))
            elif isinstance(column, str):
                names.append(column)
    if not names and rows and isinstance(rows[0], dict):
        names = list(rows[0].keys())
    return names


__all__ = ["column_names", "format_run_error", "resolve_action", "run_summary"]
