"""Compact model-facing summaries for app workspace writes."""

from __future__ import annotations

from typing import Any

from backend.modules.app_workspaces.run_path import app_run_path
from backend.modules.app_workspaces.source_diff import summarize_diff


def summarize_workspace_write(
    action: str,
    updated: Any,
    changes: dict[str, Any] | None,
    diagnostics: dict[str, Any] | None,
    *,
    unchanged: bool = False,
) -> str:
    """Tell the model what changed and which source findings remain."""

    if unchanged:
        lines = [
            f"{action} changed nothing in app workspace {updated.name!r} (id {updated.id}): "
            "what it asks for is already the current state, so nothing was written. "
            f"Revision stays {updated.revision}. If you expected a change, read the file "
            "again and build the edit from its current text."
        ]
    else:
        lines = [
            f"{action} applied to app workspace {updated.name!r} "
            f"(id {updated.id}). Revision is now {updated.revision}; "
            "pass it as expected_revision on the next edit."
        ]
        if changes is not None:
            lines.append(summarize_diff(changes))
    lines.append(
        f"The app opens at {app_run_path(updated.project_id, updated.id)}; link that path."
    )
    if diagnostics and diagnostics.get("finding_count"):
        findings = diagnostics.get("findings") or []
        summary = "; ".join(
            f"{finding.get('kind')} in {finding.get('path')}"
            for finding in findings[:4]
            if isinstance(finding, dict)
        )
        detail = f" First findings: {summary}." if summary else ""
        lines.append(
            f"{diagnostics['finding_count']} source finding(s) must be resolved before "
            f"completion.{detail} Call query_app_workspace action=read_diagnostics for "
            "the complete findings."
        )
    return "\n".join(lines)


__all__ = ["summarize_workspace_write"]
