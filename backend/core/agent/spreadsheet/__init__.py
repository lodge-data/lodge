"""Agent tools for SpreadsheetWorkspace.

The Query tool answers "what's in this workspace's workbook?" without
mutation. The Control tool writes workbook actions back into
``state_json`` and fences the realtime Y.Doc. Both agent and HTTP UI
actions share ``SpreadsheetWorkbookActionService`` so validation,
formula cached-value requirements, chart metadata, pivots, and
technical indicators have one contract.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

from backend.core.agent._citation_refs import ASSET_REFS_SCHEMA
from backend.core.agent.asset_access import require_agent_asset
from backend.core.agent.contracts import Tool
from backend.core.agent.permissions import ToolPreview
from backend.core.agent.project_capabilities import require_project_capabilities
from backend.core.agent.provenance import (
    emitter_from_invocation,
    provenance_marker,
    record_agent_action,
    record_asset_ref_citations,
    record_direct_generation,
)
from backend.core.agent.spreadsheet.locator_helpers import (
    locator_for_workbook_action,
    sheet_name,
)
from backend.core.agent.spreadsheet.query_tools import QuerySpreadsheetWorkspaceTool
from backend.core.agent.tool_previews import control_preview
from backend.core.auth.base import AuthUser
from backend.core.ontology.branch_scope import visible_scoped_row_or_none
from backend.core.spreadsheets.workbook import (
    SpreadsheetWorkbookBoundsError,
    normalize_workbook_bounds,
)
from backend.core.spreadsheets.workbook_action_budget import validate_workbook_action_shape
from backend.core.spreadsheets.workbook_action_types import SpreadsheetActionError
from backend.core.spreadsheets.workbook_actions import SpreadsheetWorkbookActionService
from backend.models.tables.spreadsheets import SpreadsheetWorkspace
from backend.modules.assets import AssetKind
from backend.modules.project_branches.copy_on_write import ensure_working_copy
from backend.modules.provenance.mutation_gateway import record_asset_state_write

_CONTROL_WORKBOOK_ACTIONS = [
    "write_cells",
    "materialize",
    "create_sheet",
    "rename_sheet",
    "delete_sheet",
    "write_range",
    "clear_range",
    "insert_rows",
    "delete_rows",
    "insert_columns",
    "delete_columns",
    "format_range",
    "set_column_widths",
    "freeze_panes",
    "merge_cells",
    "set_formulas",
    "sort_range",
    "set_filter",
    "set_conditional_formatting",
    "set_data_validation",
    "create_pivot_sheet",
    "create_chart",
    "add_technical_indicators",
]


def _state_json_size_error(state_json: dict[str, Any]) -> str | None:
    """Mirror the HTTP workbook blob cap without importing FastAPI."""
    from backend.api.spreadsheet_workspace import _MAX_STATE_JSON_BYTES

    payload = json.dumps(state_json, separators=(",", ":"))
    if len(payload.encode("utf-8")) <= _MAX_STATE_JSON_BYTES:
        return None
    return f"state_json exceeds {_MAX_STATE_JSON_BYTES} bytes; split or materialize first"


def _server_backed_state_error(state_json: dict[str, Any]) -> str | None:
    custom = state_json.get("custom")
    lodge = custom.get("lodge") if isinstance(custom, dict) else None
    if isinstance(lodge, dict) and lodge.get("view_mode") == "server_backed":
        return (
            "Large source-backed DataTable views are read-only. "
            "Edit the DataTable through its governed data workflow."
        )
    return None


class ControlSpreadsheetWorkspaceTool(Tool):
    """Mutating control plane for spreadsheet workspaces.

    Most actions mirror ``POST /api/spreadsheet-workspaces/{id}/actions``.
    ``materialize`` keeps the existing DataTable commit path because it
    writes outside the workbook JSON.
    """

    def __init__(
        self,
        session_factory,
        project_id: uuid.UUID,
        user_id: uuid.UUID | None = None,
        fallback_workspace_id: str | None = None,
        auth_user: AuthUser | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._project_id = project_id
        self._user_id = user_id
        self._fallback_workspace_id = fallback_workspace_id
        self._auth_user = auth_user

    def name(self) -> str:
        return "control_spreadsheet_workspace"

    def mutation_kind(self, tool_input: dict[str, Any]) -> str:
        action = (tool_input.get("action") or "").strip()
        if action == "materialize":
            return "materialization"
        if action in _CONTROL_WORKBOOK_ACTIONS:
            return "data_write"
        return "read"

    def schema(self) -> dict:
        return {
            "name": self.name(),
            "description": (
                "Mutating actions on a spreadsheet workspace. "
                "Actions include sheet management, range writes/clears, "
                "row/column insert/delete, formatting, formulas with "
                "cached values, sort/filter, validation, conditional "
                "formatting, pivot summary sheets, embedded Vega-Lite "
                "charts, and financial technical indicators. "
                "'materialize' writes the workbook back to its bound "
                "DataTable as a new transaction (rejects if the workspace "
                "is blank, or if the table has a newer version than the "
                "workbook, such as a replaced upload: reseed the workbook "
                "from the table first)."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": _CONTROL_WORKBOOK_ACTIONS,
                    },
                    "workspace_id": {"type": "string"},
                    "input": {
                        "type": "object",
                        "description": "Optional action-specific payload.",
                    },
                    "patch": {
                        "type": "object",
                        "description": (
                            "Univer cellData patch keyed by "
                            "sheet_id -> row_idx -> col_idx -> {v: value}. "
                            "Required when action=write_cells."
                        ),
                    },
                    "asset_refs": ASSET_REFS_SCHEMA,
                },
                "required": ["action"],
            },
        }

    async def execute(self, tool_input: dict) -> Any:
        import asyncio

        try:
            return await asyncio.to_thread(self._execute_sync, tool_input)
        except Exception as err:
            return {"error": str(err)}

    def _execute_sync(self, tool_input: dict) -> Any:
        validate_workbook_action_shape(tool_input)
        with self._session_factory() as session:
            require_project_capabilities(
                session,
                self._project_id,
                self._auth_user,
                "asset.write.content",
                action="modify spreadsheet workspaces",
            )
        action = (tool_input.get("action") or "").strip()
        ws_id_str = tool_input.get("workspace_id") or self._fallback_workspace_id
        if not ws_id_str:
            return {"error": "workspace_id is required"}
        try:
            ws_id = uuid.UUID(str(ws_id_str))
        except (TypeError, ValueError):
            return {"error": f"workspace_id is not a valid uuid: {ws_id_str!r}"}

        if action == "materialize":
            return self._materialize(ws_id)
        if action in _CONTROL_WORKBOOK_ACTIONS:
            return self._apply_workbook_action(ws_id, tool_input)
        return {"error": f"unknown action: {action!r}"}

    def _resolve(self, session, ws_id: uuid.UUID):
        # A branch working copy is a new row with a new id, and the operator
        # still holds the Main id; the visible lookup follows the logical-id
        # link so the branch's own workbook is not reported as missing.
        ws = visible_scoped_row_or_none(session, SpreadsheetWorkspace, ws_id)
        if ws is None or ws.project_id != self._project_id:
            return {"error": f"spreadsheet workspace {ws_id} not found"}
        require_agent_asset(
            session,
            project_id=self._project_id,
            asset_kind=AssetKind.SPREADSHEET_WORKSPACE,
            asset_id=ws.id,
            user=self._auth_user,
            detail=f"spreadsheet workspace {ws_id} not found",
        )
        return ws

    def _record_action_provenance(
        self,
        session,
        ws: SpreadsheetWorkspace,
        *,
        action: str,
        target_locator: dict[str, Any] | None = None,
        origin_class: str = "action_only",
        mark_type: str = "action",
        traceability: str = "exact",
        extra: dict[str, Any] | None = None,
    ) -> int:
        emitted = record_agent_action(
            session,
            context=self._invocation_context,
            target_kind=AssetKind.SPREADSHEET_WORKSPACE,
            target_id=ws.id,
            action=action,
            tenant_id=ws.tenant_id,
            user_id=self._user_id,
            target_locator=target_locator,
            origin_class=origin_class,
            mark_type=mark_type,
            traceability=traceability,
            extra=extra,
        )
        return 1 if emitted else 0

    def _record_workbook_provenance(
        self,
        session,
        ws: SpreadsheetWorkspace,
        *,
        tool_input: dict[str, Any],
        result: dict[str, Any],
        target_locator: dict[str, Any] | None,
        origin_class: str,
        mark_type: str,
        traceability: str,
    ) -> int:
        action = str(result.get("applied_action") or tool_input.get("action") or "")
        records = self._record_action_provenance(
            session,
            ws,
            action=action,
            target_locator=target_locator,
            origin_class="action_only",
            mark_type="action",
            traceability=traceability,
            extra={
                "state_version": result.get("state_version"),
                "affected_sheets": result.get("affected_sheets"),
                "content_origin_class": origin_class,
                "content_mark_type": mark_type,
            },
        )
        if mark_type in {"content", "data", "formula"}:
            records += (
                1
                if record_direct_generation(
                    session,
                    context=self._invocation_context,
                    target_kind=AssetKind.SPREADSHEET_WORKSPACE,
                    target_id=ws.id,
                    action=action,
                    tenant_id=ws.tenant_id,
                    user_id=self._user_id,
                    target_locator=target_locator,
                    traceability=traceability,
                    extra={"state_version": result.get("state_version")},
                )
                else 0
            )
            records += record_asset_ref_citations(
                session,
                raw_asset_refs=tool_input.get("asset_refs"),
                default_edge_type="evidence_for",
                target_kind=AssetKind.SPREADSHEET_WORKSPACE,
                target_id=ws.id,
                target_locator=target_locator,
                context=self._invocation_context,
                tenant_id=ws.tenant_id,
                user_id=self._user_id,
                expected_project_id=self._project_id,
            )
        return records

    def _apply_workbook_action(
        self, ws_id: uuid.UUID, tool_input: dict[str, Any]
    ) -> dict[str, Any]:
        with self._session_factory() as s:
            ws = self._resolve(s, ws_id)
            if isinstance(ws, dict):
                return ws
            if state_error := _server_backed_state_error(ws.state_json or {}):
                return {"error": state_error}
            # Fork before anything keys off the workspace id: the action
            # service, the provenance operation, the locator, and the realtime
            # reset must all name the branch-owned row, and the flush guard
            # refuses to write the Main one from inside a branch.
            ws = ensure_working_copy(
                s,
                ws,
                resource_kind=AssetKind.SPREADSHEET_WORKSPACE.value,
                display_name=ws.name,
                actor_id=self._user_id,
            )
            service = SpreadsheetWorkbookActionService(
                workspace_id=str(ws.id),
                workbook_name=ws.name,
            )
            try:
                applied = service.apply(ws.state_json or {}, tool_input)
                next_state = normalize_workbook_bounds(
                    applied.state_json,
                    enforce_excel_limits=True,
                    workbook_name=ws.name,
                )
                size_error = _state_json_size_error(next_state)
                if size_error:
                    return {"error": size_error}
            except (SpreadsheetActionError, SpreadsheetWorkbookBoundsError) as exc:
                return {"error": str(exc)}
            record_asset_state_write(
                s,
                target_kind=AssetKind.SPREADSHEET_WORKSPACE,
                target_id=ws.id,
                project_id=ws.project_id,
                tenant_id=ws.tenant_id,
                actor_id=self._user_id,
                operation_type="agent_edit",
                tool_name="spreadsheet_control.apply_action",
                unit_key="asset:whole",
                locator={},
                emitter=emitter_from_invocation(
                    self._invocation_context, fallback_user_id=self._user_id
                ),
            )
            ws.state_json = next_state
            target_locator = locator_for_workbook_action(ws, tool_input, applied.result)
            action = str(applied.result.get("applied_action") or tool_input.get("action") or "")
            content_actions = {
                "write_cells",
                "write_range",
                "set_formulas",
                "create_pivot_sheet",
                "create_chart",
                "add_technical_indicators",
                "sort_range",
            }
            provenance_records = self._record_workbook_provenance(
                s,
                ws,
                tool_input=tool_input,
                result=applied.result,
                target_locator=target_locator,
                origin_class=(
                    "deterministic_derived"
                    if action in {"set_formulas", "create_pivot_sheet", "add_technical_indicators"}
                    else "ai_direct"
                    if action in content_actions
                    else "action_only"
                ),
                mark_type=(
                    "formula"
                    if action in {"set_formulas", "add_technical_indicators"}
                    else "data"
                    if action in content_actions
                    else "action"
                ),
                traceability="exact" if target_locator else "whole_asset",
            )
            from backend.api.spreadsheet_workspace import _reset_realtime_workbook

            _reset_realtime_workbook(
                s,
                ws.id,
                next_state,
                actor_id=self._user_id,
            )
            s.add(ws)
            s.commit()
            s.refresh(ws)
            return provenance_marker(
                {"id": str(ws.id), **applied.result},
                records=provenance_records,
            )

    def _materialize(self, ws_id: uuid.UUID) -> dict[str, Any]:
        from backend.core.workspace_materialization.spreadsheet import (
            SpreadsheetWorkspaceCommitError,
            SpreadsheetWorkspaceMaterializationError,
            SpreadsheetWorkspaceMaterializationNotFoundError,
            materialize_spreadsheet_to_datatable,
        )

        with self._session_factory() as s:
            ws = self._resolve(s, ws_id)
            if isinstance(ws, dict):
                return ws
            if state_error := _server_backed_state_error(ws.state_json or {}):
                return {"error": state_error}
            try:
                result = materialize_spreadsheet_to_datatable(
                    s,
                    workspace_id=ws.id,
                    actor_id=self._user_id,
                )
                provenance_records = self._record_action_provenance(
                    s,
                    ws,
                    action="materialize",
                    target_locator={"sheet": sheet_name(ws.state_json or {}, {}, {}) or "Sheet1"},
                    origin_class="deterministic_derived",
                    mark_type="materialization",
                    traceability="whole_asset",
                    extra={
                        "datatable_id": str(result.datatable_id),
                        "transaction_id": (
                            str(result.transaction_id) if result.transaction_id else None
                        ),
                    },
                )
                s.commit()
            except (
                SpreadsheetWorkspaceMaterializationNotFoundError,
                SpreadsheetWorkspaceMaterializationError,
                SpreadsheetWorkspaceCommitError,
            ) as exc:
                return {"error": str(exc)}
            return provenance_marker(
                {
                    "datatable_id": str(result.datatable_id),
                    "transaction_id": (
                        str(result.transaction_id) if result.transaction_id else None
                    ),
                    "row_count": result.row_count,
                    "columns": result.columns,
                    "mode": result.mode,
                    "key_columns": result.key_columns,
                },
                records=provenance_records,
            )

    def preview(self, tool_input: dict[str, Any]) -> ToolPreview | None:
        return control_preview(
            tool_input,
            workspace_kind="spreadsheet_workspace",
            mutation_kind=self.mutation_kind(tool_input),
            irreversible_actions=("delete_workspace",),
        )


__all__ = [
    "ControlSpreadsheetWorkspaceTool",
    "QuerySpreadsheetWorkspaceTool",
]
