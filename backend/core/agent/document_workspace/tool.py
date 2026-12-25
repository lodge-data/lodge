"""Agent control tool for editable document workspaces."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import HTTPException
from sqlmodel import col, select

from backend.core.agent.asset_access import admitted_agent_rows, require_agent_asset
from backend.core.agent.contracts import Tool
from backend.core.agent.document_workspace.history_actions import (
    DocumentWorkspaceHistoryCommentActionsMixin,
)
from backend.core.agent.document_workspace.provenance import (
    locator_for_append,
    locator_for_text_match,
    record_document_workspace_action,
    record_document_workspace_content,
    whole_document_locator,
)
from backend.core.agent.document_workspace.tool_schema import document_workspace_tool_schema
from backend.core.agent.document_workspace.write_actions import (
    DocumentWorkspaceWriteActionsMixin,
)
from backend.core.agent.permissions import ToolPreview
from backend.core.agent.project_capabilities import require_project_capabilities
from backend.core.agent.tool_previews import control_preview
from backend.core.auth.base import AuthUser
from backend.core.policies.compliance_gates import (
    ProjectPolicyOperation,
    verify_project_export_controls,
)
from backend.models.documents.workspaces import DocumentWorkspace
from backend.modules.assets import AssetKind


class DocumentWorkspaceControlTool(
    DocumentWorkspaceWriteActionsMixin,
    DocumentWorkspaceHistoryCommentActionsMixin,
    Tool,
):
    """Create, open, edit, checkpoint, and restore document workspaces.

    Source ``Document`` rows are immutable corpus artifacts. This tool
    deliberately targets ``DocumentWorkspace`` rows so agent edits land
    in a collaborative derivative with version history and lineage.
    """

    def __init__(
        self,
        session_factory,
        project_id: uuid.UUID,
        user_id: uuid.UUID,
        user: AuthUser,
        fallback_workspace_id: str | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._project_id = project_id
        self._user_id = user_id
        self._user = user
        self._fallback_workspace_id = fallback_workspace_id

    def name(self) -> str:
        return "control_document_workspace"

    def mutation_kind(self, tool_input: dict[str, Any]) -> str:
        action = tool_input.get("action")
        if action in {
            "list",
            "open",
            "read_text",
            "native_inspect",
            "render_check",
            "list_versions",
            "read_version",
            "list_comments",
        }:
            return "read"
        if action in {
            "replace_text",
            "append_text",
            "replace_text_at",
            "native_replace",
            "add_inline_comment",
        }:
            return "content_write"
        return "action"

    def schema(self) -> dict:
        return document_workspace_tool_schema()

    async def execute(self, tool_input: dict) -> Any:
        try:
            action = tool_input.get("action")
            with self._session_factory() as session:
                require_project_capabilities(
                    session,
                    self._project_id,
                    self._user,
                    (
                        "asset.read.metadata"
                        if self.mutation_kind(tool_input) == "read"
                        else "asset.write.content"
                    ),
                    action="use this document workspace action",
                )
            if action == "list":
                return self._list_workspaces()
            if action == "open":
                workspace = self._load_workspace(tool_input)
                return self._workspace_result(workspace, action="open")
            if action == "create_from_document":
                return self._create_from_document(tool_input)
            if action == "read_text":
                return self._read_text(tool_input)
            if action == "native_inspect":
                return self._native_inspect(tool_input)
            if action == "native_replace":
                return self._native_replace(tool_input)
            if action == "render_check":
                return self._render_check(tool_input)
            if action in {"replace_text", "append_text"}:
                return self._edit_text(tool_input, append=action == "append_text")
            if action == "replace_text_at":
                return self._replace_text_at(tool_input)
            if action == "add_inline_comment":
                return self._add_inline_comment(tool_input)
            if action == "checkpoint":
                return self._checkpoint(tool_input)
            if action == "restore":
                return self._restore(tool_input)
            if action == "list_versions":
                return self._list_versions(tool_input)
            if action == "read_version":
                return self._read_version(tool_input)
            if action == "add_comment":
                return self._add_comment(tool_input)
            if action == "list_comments":
                return self._list_comments(tool_input)
            if action == "delete_comment":
                return self._delete_comment(tool_input)
            return {"error": f"Unsupported action: {action}"}
        except (HTTPException, ValueError) as exc:
            detail = exc.detail if isinstance(exc, HTTPException) else str(exc)
            return {"error": detail}

    def _workspace_id_from_input(self, tool_input: dict) -> uuid.UUID:
        raw = tool_input.get("workspace_id") or self._fallback_workspace_id
        if not raw:
            raise ValueError("workspace_id is required")
        return uuid.UUID(str(raw))

    def _whole_document_locator(self) -> dict[str, Any]:
        return whole_document_locator()

    def _locator_for_text_match(
        self,
        workspace: DocumentWorkspace,
        needle: str,
    ) -> dict[str, Any]:
        return locator_for_text_match(workspace, needle)

    def _locator_for_append(self, workspace: DocumentWorkspace) -> dict[str, Any]:
        return locator_for_append(workspace)

    def _record_action_provenance(
        self,
        session: Any,
        workspace: DocumentWorkspace,
        *,
        action: str,
        target_locator: dict[str, Any] | None = None,
        origin_class: str = "action_only",
        mark_type: str = "action",
        traceability: str = "exact",
        extra: dict[str, Any] | None = None,
    ) -> int:
        return record_document_workspace_action(
            session,
            invocation_context=self._invocation_context,
            user_id=self._user_id,
            workspace=workspace,
            action=action,
            target_locator=target_locator,
            origin_class=origin_class,
            mark_type=mark_type,
            traceability=traceability,
            extra=extra,
        )

    def _record_content_provenance(
        self,
        session: Any,
        workspace: DocumentWorkspace,
        *,
        tool_input: dict,
        action: str,
        target_locator: dict[str, Any],
        traceability: str,
        extra: dict[str, Any] | None = None,
    ) -> int:
        return record_document_workspace_content(
            session,
            invocation_context=self._invocation_context,
            project_id=self._project_id,
            user_id=self._user_id,
            workspace=workspace,
            tool_input=tool_input,
            action=action,
            target_locator=target_locator,
            traceability=traceability,
            extra=extra,
        )

    def _load_workspace(self, tool_input: dict) -> DocumentWorkspace:
        workspace_id = self._workspace_id_from_input(tool_input)
        with self._session_factory() as session:
            verify_project_export_controls(
                session,
                self._project_id,
                self._user,
                operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
            )
            workspace = session.get(DocumentWorkspace, workspace_id)
            if workspace is None or workspace.project_id != self._project_id:
                raise ValueError("Document workspace not found")
            require_agent_asset(
                session,
                project_id=self._project_id,
                asset_kind=AssetKind.DOCUMENT_WORKSPACE,
                asset_id=workspace.id,
                user=self._user,
                detail="Document workspace not found",
            )
            return workspace

    def _list_workspaces(self) -> dict[str, Any]:
        with self._session_factory() as session:
            verify_project_export_controls(
                session,
                self._project_id,
                self._user,
                operation=ProjectPolicyOperation.ASSET_READ_METADATA,
            )
            rows = admitted_agent_rows(
                session,
                project_id=self._project_id,
                asset_kind=AssetKind.DOCUMENT_WORKSPACE,
                statement=select(DocumentWorkspace)
                .where(DocumentWorkspace.project_id == self._project_id)
                .where(col(DocumentWorkspace.archived_at).is_(None))
                .order_by(col(DocumentWorkspace.updated_at).desc(), col(DocumentWorkspace.id)),
                user=self._user,
                limit=25,
            )
            return {
                "workspaces": [
                    {
                        "id": str(row.id),
                        "name": row.name,
                        "source_document_id": (
                            str(row.source_document_id) if row.source_document_id else None
                        ),
                        "updated_at": row.updated_at.isoformat(),
                    }
                    for row in rows
                ]
            }

    @staticmethod
    def _workspace_result(
        workspace: DocumentWorkspace,
        *,
        action: str,
        include_text: bool = False,
    ) -> dict[str, Any]:
        command: dict[str, Any] = {
            "open_workspace": "document_workspace",
            "workspace_id": str(workspace.id),
            "action": action,
        }
        result: dict[str, Any] = {
            "render_hint": "document_workspace_command",
            "command": command,
            "workspace": {
                "id": str(workspace.id),
                "name": workspace.name,
                "source_document_id": (
                    str(workspace.source_document_id) if workspace.source_document_id else None
                ),
                "updated_at": workspace.updated_at.isoformat(),
            },
        }
        if include_text:
            result["workspace"]["materialized_text"] = workspace.materialized_text
            command["materialized_text"] = workspace.materialized_text
        return result

    def preview(self, tool_input: dict[str, Any]) -> ToolPreview | None:
        return control_preview(
            tool_input,
            workspace_kind="document_workspace",
            mutation_kind=self.mutation_kind(tool_input),
            irreversible_actions=("delete", "delete_workspace"),
        )
