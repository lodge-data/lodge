"""Build-mode asset and capability router.

This tool is intentionally small in prompt surface and broad in reach:
it lets the agent discover registry-backed build capabilities, open/create
workspace tabs, dispatch workspace-owned controls, and invoke project-level
controls without loading every control tool schema into the model context.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from typing import Any

from sqlalchemy import func
from sqlmodel import col, select

from backend.core.agent import permissions
from backend.core.agent.contracts import Tool
from backend.core.agent.permissions import ToolPreview
from backend.core.agent.tool_previews import control_preview
from backend.core.agent.workspace_build.capabilities import list_build_capabilities
from backend.core.agent.workspace_build.downstream_controls import (
    attach_downstream_transform,
)
from backend.core.agent.workspace_build.schema import build_workspace_asset_schema
from backend.core.agent.workspace_capabilities import (
    get_capability_by_kind,
)
from backend.core.agent.workspace_capabilities.build import (
    get_build_control_capability,
)
from backend.core.agent.workspace_tabs.tools import (
    OpenWorkspaceTabTool,
    _list_open_tabs,
    _load_conversation,
    _tabs_state_dict,
)
from backend.core.auth.base import AuthUser
from backend.core.authz.resolver import resolve_project_authz
from backend.core.registry import ToolContext, all_workspace_modules
from backend.core.registry.modules import WorkspaceModule
from backend.models.knowledge.entities import Entity
from backend.models.tables.data_tables import DataTable


class BuildWorkspaceAssetTool(Tool):
    """Registry-backed build router for workspace assets and pipelines.

    Research mode never sees this tool; :mod:`backend.core.agent.registry`
    filters it out as a build-only query-tier tool. In build mode it is
    the compact entrypoint for "what can I make here?", "dispatch this
    operation to that workspace's real control tool", and "wire this
    project-level build capability."
    """

    def __init__(
        self,
        *,
        session_factory,
        conversation_id: uuid.UUID,
        project_id: uuid.UUID,
        user_id: uuid.UUID,
        auth_user: AuthUser | None,
        active_workspace_id: str | None = None,
        active_workspace_kind: str | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._conversation_id = conversation_id
        self._project_id = project_id
        self._user_id = user_id
        self._auth_user = auth_user
        self._active_workspace_id = active_workspace_id
        self._active_workspace_kind = active_workspace_kind

    def name(self) -> str:
        return "build_workspace_asset"

    def schema(self) -> dict:
        return build_workspace_asset_schema()

    async def execute(self, tool_input: dict) -> Any:
        action = tool_input.get("action")
        if action == "list_capabilities":
            return self._list_capabilities(tool_input)
        if action == "list_workspaces":
            return self._list_workspaces(tool_input)
        if action == "open_workspace":
            return await self._open_workspace(tool_input)
        if action == "invoke_control":
            return await self._invoke_control(tool_input)
        return {"error": f"Unsupported action: {action}"}

    def _list_capabilities(self, tool_input: dict[str, Any] | None = None) -> dict[str, Any]:
        return list_build_capabilities(tool_input)

    def _list_workspaces(self, tool_input: dict[str, Any]) -> dict[str, Any]:
        module, err = self._resolve_module(tool_input.get("workspace_kind"))
        if err is not None:
            return {"error": err}
        assert module is not None
        limit = tool_input.get("limit", 50)
        try:
            limit_int = max(1, min(int(limit), 100))
        except (TypeError, ValueError):
            return {"error": "limit must be an integer"}

        model = module.model_loader()
        stmt = select(model).where(getattr(model, "project_id") == self._project_id)
        workspace_kind_col = getattr(model, "workspace_kind", None)
        if workspace_kind_col is not None:
            stmt = stmt.where(workspace_kind_col == module.workspace_kind)
        # Exclude archived (soft-deleted) workspaces so a deleted automation does
        # not keep showing up in the agent's workspace list and get reported as
        # still existing.
        archived_col = getattr(model, "archived_at", None)
        if archived_col is not None:
            stmt = stmt.where(col(archived_col).is_(None))
        order_col = getattr(model, "updated_at", None) or getattr(model, "created_at", None)
        if order_col is not None:
            stmt = stmt.order_by(col(order_col).desc())
        stmt = stmt.limit(limit_int)
        with self._session_factory() as session:
            if self._auth_user is None:
                return {"error": "agent tool not authenticated; cannot list workspaces"}
            if resolve_project_authz(session, self._project_id, self._auth_user) is None:
                return {"error": "Project not found"}
            rows = list(session.exec(stmt).all())
        return {
            "render_hint": "workspace_list",
            "workspace_kind": module.workspace_kind,
            "workspaces": [
                {
                    "id": str(row.id),
                    "name": getattr(row, module.name_column),
                    "workspace_kind": module.workspace_kind,
                    "updated_at": row.updated_at.isoformat()
                    if getattr(row, "updated_at", None)
                    else None,
                }
                for row in rows
                if getattr(row, module.name_column, None) is not None
            ],
            "limit": limit_int,
        }

    async def _open_workspace(self, tool_input: dict) -> dict[str, Any]:
        workspace_kind = tool_input.get("workspace_kind")
        document_editor_activation_deferred = (
            workspace_kind == "document_workspace" and tool_input.get("activate_editor") is not True
        )
        opener = OpenWorkspaceTabTool(
            self._session_factory,
            self._conversation_id,
            self._user_id,
            self._project_id,
            auth_user=self._auth_user,
        )
        result = await opener.execute(
            {
                "workspace_kind": workspace_kind,
                "workspace_id": tool_input.get("workspace_id"),
                "label": tool_input.get("label"),
                "set_active": (
                    False
                    if document_editor_activation_deferred
                    else tool_input.get("set_active", True)
                ),
            }
        )
        if document_editor_activation_deferred:
            result = self._deactivate_document_workspace_tab(result)
            result["editor_activation_deferred"] = True
            result["warning"] = (
                "Document workspace tab was opened without activating the "
                "Collabora editor. Use invoke_control with "
                "control_document_workspace for edits first; call "
                "open_workspace with activate_editor=true only after the "
                "write succeeds or when the user explicitly wants the live editor."
            )
        return result

    def _deactivate_document_workspace_tab(self, result: dict[str, Any]) -> dict[str, Any]:
        opened_tab = result.get("opened_tab")
        if not isinstance(opened_tab, dict):
            return result
        tab_id_raw = opened_tab.get("id")
        if not isinstance(tab_id_raw, str):
            return result
        try:
            tab_id = uuid.UUID(tab_id_raw)
        except ValueError:
            return result
        with self._session_factory() as session:
            conv = _load_conversation(session, self._conversation_id)
            if conv is None or conv.active_tab_id != tab_id:
                return result
            conv.active_tab_id = None
            session.add(conv)
            session.commit()
            tabs = _list_open_tabs(session, self._conversation_id)
            result.update(_tabs_state_dict(session, conv, tabs))
            result["opened_tab"] = next(
                (
                    tab
                    for tab in result.get("tabs", [])
                    if isinstance(tab, dict) and tab.get("id") == tab_id_raw
                ),
                opened_tab,
            )
        return result

    async def _invoke_control(self, tool_input: dict) -> dict[str, Any]:
        control_name = tool_input.get("control_tool")
        if isinstance(control_name, str) and get_build_control_capability(control_name):
            return await self._invoke_project_build_control(control_name, tool_input)

        module, err = self._resolve_module_for_control(
            tool_input.get("workspace_kind"),
            control_name,
        )
        if err is not None:
            return {"error": err}
        assert module is not None
        if not isinstance(control_name, str) or not control_name:
            return {"error": "control_tool is required for invoke_control"}
        payload = tool_input.get("payload")
        if payload is None:
            payload = {}
        if not isinstance(payload, dict):
            return {"error": "payload must be an object"}

        ctx = self._tool_context()
        for factory in module.control_tool_factories:
            tool = factory(ctx)
            if tool is None or tool.name() != control_name:
                continue
            result = await tool.execute(payload)
            if isinstance(result, dict):
                await self._open_command_workspace(result)
            return result
        available = []
        cap = get_capability_by_kind(module.workspace_kind)
        if cap is not None:
            available = list(cap.control_tool_names)
        return {
            "error": (
                f"{control_name!r} is not registered for "
                f"workspace_kind={module.workspace_kind!r}. "
                f"Available: {available or '(none)'}"
            )
        }

    def _resolve_module(self, raw_kind: Any) -> tuple[WorkspaceModule | None, str | None]:
        if not isinstance(raw_kind, str) or not raw_kind:
            return None, "workspace_kind is required"
        for module in all_workspace_modules():
            if module.workspace_kind == raw_kind:
                return module, None
        return None, f"Unknown workspace_kind: {raw_kind}"

    def _resolve_module_for_control(
        self,
        raw_kind: Any,
        control_name: Any,
    ) -> tuple[WorkspaceModule | None, str | None]:
        if isinstance(raw_kind, str) and raw_kind:
            return self._resolve_module(raw_kind)
        if not isinstance(control_name, str) or not control_name:
            return None, "workspace_kind is required"
        matches: list[WorkspaceModule] = []
        for module in all_workspace_modules():
            cap = get_capability_by_kind(module.workspace_kind)
            if cap is not None and control_name in cap.control_tool_names:
                matches.append(module)
        if len(matches) == 1:
            return matches[0], None
        if not matches:
            return None, (
                f"workspace_kind is required because control_tool "
                f"{control_name!r} is not registered in workspace capabilities"
            )
        kinds = [module.workspace_kind for module in matches]
        return None, (
            f"workspace_kind is required because control_tool "
            f"{control_name!r} is registered for multiple workspace kinds: {kinds}"
        )

    async def _invoke_project_build_control(
        self,
        control_name: str,
        tool_input: dict[str, Any],
    ) -> dict[str, Any]:
        if control_name == "control_engagement":
            from backend.core.agent.workspace_build.engagement_controls import (
                run_engagement_control,
            )

            return run_engagement_control(
                session_factory=self._session_factory,
                project_id=self._project_id,
                auth_user=self._auth_user,
                tool_input=tool_input,
            )
        if control_name == "pipeline_connector_downstream_transform":
            result = attach_downstream_transform(
                session_factory=self._session_factory,
                project_id=self._project_id,
                auth_user=self._auth_user,
                tool_input=tool_input,
            )
            if isinstance(result, dict):
                await self._open_command_workspace(result)
            return result
        if control_name == "pipeline_generate_workflow":
            from backend.core.agent.workspace_build.pipeline_controls import generate_workflow

            result = generate_workflow(
                session_factory=self._session_factory,
                project_id=self._project_id,
                conversation_id=self._conversation_id,
                auth_user=self._auth_user,
                tool_input=tool_input,
            )
            if isinstance(result, dict):
                await self._open_command_workspace(result)
            return result
        return {"error": f"Unsupported build control: {control_name}"}

    def _tool_context(self) -> ToolContext:
        """Build the same project-aware context used by the main registry.

        Workspace module control factories are allowed to decline registration
        based on project state. Network controls, for example, require entities;
        mapping controls require active DataTables. The build router is a compact
        proxy for those controls, so it must pass the same metadata instead of
        the zero-valued ToolContext defaults.
        """

        with self._session_factory() as session:
            entity_count = session.exec(
                select(func.count())
                .select_from(Entity)
                .where(Entity.project_id == self._project_id)
            ).one()
            tables = session.exec(
                select(DataTable).where(
                    DataTable.project_id == self._project_id,
                    DataTable.status == "active",
                    col(DataTable.archived_at).is_(None),
                )
            ).all()
            tables = self._agent_tables(session, tables)
        tables_meta = tuple(
            {
                "id": str(table.id),
                "pg_table_name": table.pg_table_name,
                "display_name": table.display_name,
                "columns": table.columns or [],
                "row_count": table.row_count or 0,
            }
            for table in tables
        )
        return ToolContext(
            project_id=self._project_id,
            user_id=self._user_id,
            conversation_id=self._conversation_id,
            session_factory=self._session_factory,
            auth_user=self._auth_user,
            active_workspace_id=self._active_workspace_id,
            active_workspace_kind=self._active_workspace_kind,
            entity_count=entity_count,
            tables_meta=tables_meta,
        )

    def _agent_tables(self, session: Any, tables: Sequence[DataTable]) -> list[DataTable]:
        """Tables the control tools may describe to the model for this person."""
        from backend.core.agent.authorized_tools import agent_principal
        from backend.core.agent.project_sql_catalog import agent_usable_tables

        caller = agent_principal(session, self._user_id, self._auth_user)
        authz = resolve_project_authz(session, self._project_id, caller)
        if not tables or authz is None:
            return []
        if not {"asset.read.metadata", "asset.read.content"} <= authz.capabilities:
            return []
        return agent_usable_tables(session, self._project_id, caller, tables)

    async def _open_command_workspace(self, result: dict[str, Any]) -> None:
        """Persist a tab when a control tool returns an open command.

        Older control tools only sent ``command.open_workspace`` to the
        frontend. The build router also updates the server-side tab
        strip so subsequent UI hydration sees the workspace opened.
        Failures are non-fatal because the control action already
        succeeded; the error is attached for visibility.
        """
        command = result.get("command")
        if not isinstance(command, dict):
            return
        workspace_kind = command.get("open_workspace")
        workspace_id = command.get("workspace_id") or command.get("workspaceId")
        if not isinstance(workspace_kind, str) or not isinstance(workspace_id, str):
            return
        opened = await self._open_workspace(
            {
                "workspace_kind": workspace_kind,
                "workspace_id": workspace_id,
                "set_active": True,
            }
        )
        if "tabs" in opened:
            result["tabs"] = opened.get("tabs")
            result["active_tab_id"] = opened.get("active_tab_id")
            result["opened_tab"] = opened.get("opened_tab")
        elif "error" in opened:
            result["tab_sync_error"] = opened["error"]

    # Read actions taken from this tool's own dispatch, not guessed.
    _READ_ACTIONS = frozenset({"list_capabilities", "list_workspaces"})

    def history_token_budget(self) -> int | None:
        # A workspace kind's guidance is one item the agent authors against.
        # Past the standard budget the bound drops that single item whole, so
        # the lookup for ontology or workflow_automation answered with nothing.
        return 6_000

    def mutation_kind(self, tool_input: dict[str, Any]) -> str:
        action = str(tool_input.get("action") or "").strip()
        if action in self._READ_ACTIONS:
            return permissions.READ
        # Gated, but deliberately ``unclassified`` rather than a named
        # write kind. A named kind also obliges the provenance contract in
        # the loop, and these tools do not emit lineage markers.
        return permissions.UNCLASSIFIED

    def preview(self, tool_input: dict[str, Any]) -> ToolPreview | None:
        return control_preview(
            tool_input,
            workspace_kind="workspace_asset",
            mutation_kind=self.mutation_kind(tool_input),
            irreversible_actions=(),
        )
