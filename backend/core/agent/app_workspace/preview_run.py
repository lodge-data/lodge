"""Approval-gated command payload for running an exact app revision."""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import Session

from backend.core.agent.contracts import AgentInvocationContext
from backend.core.agent.provenance import provenance_marker, record_agent_action
from backend.models.workspaces.app import AppWorkspace
from backend.modules.app_workspaces.preview_requests import record_preview_request
from backend.modules.app_workspaces.preview_steps import parse_steps
from backend.modules.app_workspaces.runtime_diagnostics import clear_report
from backend.modules.assets import AssetKind


def request_preview_run(
    session: Session,
    workspace: AppWorkspace,
    tool_input: dict[str, Any],
    *,
    invocation_context: AgentInvocationContext | None,
    user_id: uuid.UUID | None,
) -> dict[str, Any]:
    expected_revision = tool_input.get("expected_revision")
    if expected_revision != workspace.revision:
        raise ValueError(
            f"revision conflict: expected {expected_revision}, current {workspace.revision}"
        )
    steps = parse_steps(tool_input.get("steps"))
    emitted = record_agent_action(
        session,
        context=invocation_context,
        target_kind=AssetKind.APP_WORKSPACE,
        target_id=workspace.id,
        action="run_preview",
        tenant_id=workspace.tenant_id,
        user_id=user_id,
        target_locator=None,
    )
    session.commit()
    clear_report(workspace.id)
    queued = record_preview_request(
        workspace.id, workspace.revision, requested_by=user_id, steps=steps
    )
    delivery = (
        "A chat your operator has on screen opens the app and runs it. So does any page "
        "where they already have it open. Call query_app_workspace with "
        "action=wait_for_diagnostics and require reported_revision to match before "
        "claiming the runtime result. If it reports "
        "runtime.state=no_browser_attached, do not request another run."
        if queued
        else "The run request could not be queued for the browser, so only a browser "
        "showing this chat live will run it. Call query_app_workspace with "
        "action=wait_for_diagnostics once; if no report for this revision arrives, finish "
        "the work, link the app, and say you have not seen it on screen."
    )
    return provenance_marker(
        {
            "action": "run_preview",
            "render_hint": "app_workspace_command",
            "command": {
                "action": "run_preview",
                "open_workspace": "app",
                "workspace_id": str(workspace.id),
                "workspace_name": workspace.name,
                "workspace_revision": workspace.revision,
                "view": "preview",
                "run": True,
                "steps": steps,
            },
            "_llm_summary": (
                f"Approved preview run requested for app workspace {workspace.name!r} "
                f"at revision {workspace.revision}. {delivery}"
            ),
        },
        records=1 if emitted else 0,
    )


__all__ = ["request_preview_run"]
