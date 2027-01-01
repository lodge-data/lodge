"""Agent read tool for React app workspaces."""

from __future__ import annotations

import asyncio
import uuid
from typing import Any, cast

from sqlalchemy.orm import load_only
from sqlmodel import col, select

from backend.core.agent.app_workspace.building_guide import READ_BUILDING_GUIDE, building_guide
from backend.core.agent.app_workspace.code_search import query_code
from backend.core.agent.app_workspace.diagnostics import (
    browser_run_cannot_report,
    full_diagnostics,
)
from backend.core.agent.app_workspace.manifest import workspace_manifest
from backend.core.agent.app_workspace.sdk_reference import (
    app_sdk_reference,
    find_in_sdk_reference,
)
from backend.core.agent.asset_access import admitted_agent_page, require_agent_asset
from backend.core.agent.contracts import Tool
from backend.core.agent.loop.model_payload import PageSpec
from backend.core.agent.project_capabilities import require_project_capabilities
from backend.core.auth.base import AuthUser
from backend.core.ontology.branch_scope import branch_scope_clause, visible_scoped_row_or_none
from backend.core.policies.compliance_gates import (
    ProjectPolicyOperation,
    verify_project_export_controls,
)
from backend.models.workspaces.app import AppWorkspace
from backend.modules.app_workspaces.run_path import app_run_path
from backend.modules.app_workspaces.runtime_diagnostics import wait_for_report
from backend.modules.assets import AssetKind
from backend.modules.versions.core.service import count_versions, list_versions

# Codex exposes command output to the model with a 10k-token default cap and
# relies on the caller to request another slice. Keep one JSON-encoded source
# chunk comfortably below that same budget so escaping cannot silently cut it.
READ_CHUNK_CHARS = 18_000
APP_READ_HISTORY_TOKENS = 10_000


class QueryAppWorkspaceTool(Tool):
    def __init__(
        self,
        session_factory,
        project_id: uuid.UUID,
        *,
        auth_user: AuthUser | None,
        fallback_workspace_id: str | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._project_id = project_id
        self._auth_user = auth_user
        self._fallback_workspace_id = fallback_workspace_id

    def name(self) -> str:
        return "query_app_workspace"

    def is_read_only(self) -> bool:
        return True

    def history_token_budget(self) -> int | None:
        return APP_READ_HISTORY_TOKENS

    def paged_collections(self) -> dict[str, PageSpec]:
        return {
            "rows": PageSpec(path="rows", carry_params=("action",)),
            "entries": PageSpec(path="entries", carry_params=("action", "workspace_id")),
            "matches": PageSpec(
                path="matches",
                carry_params=(
                    "action",
                    "workspace_id",
                    "pattern",
                    "path_pattern",
                    "case_sensitive",
                ),
            ),
            "versions": PageSpec(
                path="versions",
                carry_params=("action", "workspace_id"),
            ),
            "files": PageSpec(path="files", carry_params=("action", "workspace_id")),
            "directories": PageSpec(path="directories", carry_params=("action", "workspace_id")),
        }

    def schema(self) -> dict:
        return {
            "name": self.name(),
            "description": (
                "Read React app workspace metadata, files, dependencies, versions, "
                "and diagnostics. read_sdk_reference takes a pattern of one or more method names. "
                "wait_for_diagnostics waits briefly for browser evidence "
                "from the current revision and also reports static defects. When no report "
                "for the current revision exists yet, runtime.state says what happened to "
                "the requested run: running_in_browser or waiting_for_browser (wait again, "
                "do not request another run), or no_browser_attached (nobody has the app "
                "on screen: stop retrying, finish the work and link the app)."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": [
                            "list_workspaces",
                            "read_workspace",
                            "read_file",
                            "list_tree",
                            "grep",
                            "list_versions",
                            READ_BUILDING_GUIDE,
                            "read_sdk_reference",
                            "read_diagnostics",
                            "wait_for_diagnostics",
                        ],
                    },
                    "workspace_id": {"type": "string"},
                    "path": {"type": "string"},
                    "pattern": {"type": "string"},
                    "path_pattern": {"type": "string"},
                    "case_sensitive": {"type": "boolean"},
                    "offset": {"type": "integer", "minimum": 0},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 100},
                    "timeout_seconds": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": 15,
                    },
                },
                "required": ["action"],
            },
        }

    async def execute(self, tool_input: dict) -> Any:
        try:
            return await asyncio.to_thread(self._execute_sync, tool_input)
        except Exception as exc:  # noqa: BLE001 - tool errors are structured for the model
            return {"error": str(exc)}

    def _execute_sync(self, tool_input: dict[str, Any]) -> Any:
        action = str(tool_input.get("action") or "")
        with self._session_factory() as session:
            self._require_viewer(session)
            if action == "list_workspaces":
                offset = int(tool_input.get("offset") or 0)
                limit = int(tool_input.get("limit") or 50)
                if offset < 0 or limit < 1 or limit > 100:
                    raise ValueError("offset must be non-negative and limit must be 1-100")
                listing = admitted_agent_page(
                    session,
                    project_id=self._project_id,
                    asset_kind=AssetKind.APP_WORKSPACE,
                    statement=select(AppWorkspace)
                    .options(
                        load_only(
                            cast(Any, AppWorkspace.id),
                            cast(Any, AppWorkspace.project_id),
                            cast(Any, AppWorkspace.name),
                            cast(Any, AppWorkspace.description),
                            cast(Any, AppWorkspace.revision),
                            cast(Any, AppWorkspace.updated_at),
                        )
                    )
                    .where(AppWorkspace.project_id == self._project_id)
                    .where(branch_scope_clause(AppWorkspace))
                    .where(col(AppWorkspace.archived_at).is_(None))
                    .order_by(col(AppWorkspace.updated_at).desc(), col(AppWorkspace.id)),
                    user=self._auth_user,
                    limit=limit,
                    offset=offset,
                )
                page = listing.rows
                has_more = listing.has_more
                next_offset = listing.next_offset
                return {
                    "rows": [
                        {
                            "id": str(row.id),
                            "project_id": str(row.project_id),
                            "name": row.name,
                            "run_path": app_run_path(row.project_id, row.id),
                            "description": row.description,
                            "revision": row.revision,
                            "updated_at": row.updated_at.isoformat(),
                        }
                        for row in page
                    ],
                    "row_count": len(page),
                    "has_more": has_more,
                    "next_offset": next_offset if has_more else None,
                }
            if action == READ_BUILDING_GUIDE:
                return building_guide()
            if action == "read_sdk_reference":
                pattern = str(tool_input.get("pattern") or "").strip()
                if pattern:
                    return find_in_sdk_reference(pattern)
                reference = app_sdk_reference()
                return {
                    "method_names": [method["name"] for method in reference["methods"]],
                    "find_one_with": "the same action with pattern set to method names",
                    **reference,
                }
            workspace = self._workspace(session, tool_input)
            if action == "read_workspace":
                return workspace_manifest(workspace, tool_input)
            if action == "read_diagnostics":
                return full_diagnostics(workspace)
            if action == "wait_for_diagnostics":
                timeout_seconds = int(tool_input.get("timeout_seconds") or 12)
                if timeout_seconds < 1 or timeout_seconds > 15:
                    raise ValueError("timeout_seconds must be 1-15")
                wait_for_report(
                    workspace.id,
                    revision=workspace.revision,
                    timeout_seconds=timeout_seconds,
                    nothing_coming=lambda: browser_run_cannot_report(workspace),
                )
                return full_diagnostics(workspace)
            if action == "read_file":
                path = str(tool_input.get("path") or "")
                if path not in workspace.source_files:
                    raise ValueError(f"source file not found: {path!r}")
                offset = int(tool_input.get("offset") or 0)
                if offset < 0:
                    raise ValueError("offset must be non-negative")
                content = workspace.source_files[path]
                chunk = content[offset : offset + READ_CHUNK_CHARS]
                next_offset = offset + len(chunk)
                return {
                    "workspace_id": str(workspace.id),
                    "revision": workspace.revision,
                    "path": path,
                    "content": chunk,
                    "offset": offset,
                    "next_offset": next_offset if next_offset < len(content) else None,
                    "complete": next_offset >= len(content),
                    "total_chars": len(content),
                }
            if action in {"list_tree", "grep"}:
                return query_code(workspace, action, tool_input)
            if action == "list_versions":
                offset = int(tool_input.get("offset") or 0)
                limit = int(tool_input.get("limit") or 50)
                if offset < 0 or limit < 1 or limit > 100:
                    raise ValueError("offset must be non-negative and limit must be 1-100")
                versions = list_versions(
                    session,
                    AssetKind.APP_WORKSPACE,
                    workspace.id,
                    limit=limit,
                    offset=offset,
                )
                total = count_versions(session, AssetKind.APP_WORKSPACE, workspace.id)
                next_offset = offset + len(versions)
                return {
                    "workspace_id": str(workspace.id),
                    "versions": [
                        {
                            "id": str(version.id),
                            "version_number": version.version_number,
                            "label": version.label,
                            "created_at": version.created_at.isoformat(),
                            "revision": version.snapshot.get("revision"),
                        }
                        for version in versions
                    ],
                    "total": total,
                    "has_more": next_offset < total,
                    "next_offset": next_offset if next_offset < total else None,
                }
            raise ValueError(f"unknown action: {action!r}")

    def _require_viewer(self, session) -> None:
        # app.read, the same capability backend/api/workspaces/app.py requires of
        # a human reading an app workspace.
        require_project_capabilities(
            session,
            self._project_id,
            self._auth_user,
            "app.read",
            action="read this app workspace",
        )
        verify_project_export_controls(
            session,
            self._project_id,
            self._auth_user,
            operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
        )

    def _workspace(self, session, tool_input: dict[str, Any]) -> AppWorkspace:
        raw = tool_input.get("workspace_id") or self._fallback_workspace_id
        try:
            workspace_id = uuid.UUID(str(raw))
        except (TypeError, ValueError) as exc:
            raise ValueError("workspace_id must be a UUID") from exc
        row = visible_scoped_row_or_none(session, AppWorkspace, workspace_id)
        if row is None or row.project_id != self._project_id:
            raise ValueError("App workspace not found")
        require_agent_asset(
            session,
            project_id=self._project_id,
            asset_kind=AssetKind.APP_WORKSPACE,
            asset_id=row.id,
            user=self._auth_user,
            detail="App workspace not found",
        )
        return row


__all__ = ["QueryAppWorkspaceTool"]
