"""Provenance helpers for document workspace agent actions."""

from __future__ import annotations

import uuid
from typing import Any

from backend.core.agent.contracts import AgentInvocationContext
from backend.core.agent.provenance import (
    record_agent_action,
    record_asset_ref_citations,
    record_direct_generation,
)
from backend.models.documents.workspaces import DocumentWorkspace
from backend.modules.assets import AssetKind


def whole_document_locator() -> dict[str, Any]:
    return {"workspace_path": "document"}


def locator_for_text_match(
    workspace: DocumentWorkspace,
    needle: str,
) -> dict[str, Any]:
    text = workspace.materialized_text or ""
    offset = text.find(needle)
    if offset < 0:
        return whole_document_locator()
    return {
        "workspace_path": "document",
        "start_offset": offset,
        "end_offset": offset + len(needle),
    }


def locator_for_append(workspace: DocumentWorkspace) -> dict[str, Any]:
    text = workspace.materialized_text or ""
    paragraphs = [part for part in text.split("\n\n") if part.strip()]
    return {
        "workspace_path": "document",
        "paragraph_id": len(paragraphs),
    }


def record_document_workspace_action(
    session: Any,
    *,
    invocation_context: AgentInvocationContext | None,
    user_id: uuid.UUID,
    workspace: DocumentWorkspace,
    action: str,
    target_locator: dict[str, Any] | None = None,
    origin_class: str = "action_only",
    mark_type: str = "action",
    traceability: str = "exact",
    extra: dict[str, Any] | None = None,
) -> int:
    emitted = record_agent_action(
        session,
        context=invocation_context,
        target_kind=AssetKind.DOCUMENT_WORKSPACE,
        target_id=workspace.id,
        action=action,
        tenant_id=workspace.tenant_id,
        user_id=user_id,
        target_locator=target_locator,
        origin_class=origin_class,
        mark_type=mark_type,
        traceability=traceability,
        extra=extra,
    )
    return 1 if emitted else 0


def record_document_workspace_content(
    session: Any,
    *,
    invocation_context: AgentInvocationContext | None,
    project_id: uuid.UUID,
    user_id: uuid.UUID,
    workspace: DocumentWorkspace,
    tool_input: dict[str, Any],
    action: str,
    target_locator: dict[str, Any],
    traceability: str,
    extra: dict[str, Any] | None = None,
) -> int:
    records = record_document_workspace_action(
        session,
        invocation_context=invocation_context,
        user_id=user_id,
        workspace=workspace,
        action=action,
        target_locator=target_locator,
        origin_class="action_only",
        mark_type="action",
        traceability=traceability,
        extra=extra,
    )
    records += (
        1
        if record_direct_generation(
            session,
            context=invocation_context,
            target_kind=AssetKind.DOCUMENT_WORKSPACE,
            target_id=workspace.id,
            action=action,
            tenant_id=workspace.tenant_id,
            user_id=user_id,
            target_locator=target_locator,
            traceability=traceability,
            extra=extra,
        )
        else 0
    )
    records += record_asset_ref_citations(
        session,
        raw_asset_refs=tool_input.get("asset_refs"),
        default_edge_type="summarizes",
        target_kind=AssetKind.DOCUMENT_WORKSPACE,
        target_id=workspace.id,
        target_locator=target_locator,
        context=invocation_context,
        tenant_id=workspace.tenant_id,
        user_id=user_id,
        expected_project_id=project_id,
    )
    return records
