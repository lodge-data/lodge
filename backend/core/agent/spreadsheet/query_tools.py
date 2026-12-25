"""Read-only agent tools for SpreadsheetWorkspace."""

from __future__ import annotations

import base64
import hashlib
import json
import uuid
from typing import Any, cast

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy.orm import defer
from sqlmodel import col, select

from backend.config import settings
from backend.core.agent.asset_access import (
    admitted_agent_assets,
    agent_asset_operation_visible,
    agent_asset_read_scope,
    require_agent_asset,
)
from backend.core.agent.contracts import Tool
from backend.core.agent.project_capabilities import require_project_capabilities
from backend.core.auth.base import AuthUser
from backend.core.db.statement_budget import statement_budget
from backend.core.spreadsheets.workbook import (
    DEFAULT_WORKSHEET_COLUMN_COUNT,
    DEFAULT_WORKSHEET_ROW_COUNT,
    cell_data_bounds,
)
from backend.core.spreadsheets.workbook_action_budget import validate_workbook_action_shape
from backend.core.spreadsheets.workbook_actions import SpreadsheetWorkbookActionService
from backend.models.tables.spreadsheets import SpreadsheetWorkspace
from backend.modules.assets import AssetKind

_MAX_PREVIEW_ROWS = 200
_MAX_LIST_PAGE = 20
_TOOL_STATEMENT_TIMEOUT_MS = 15_000
_TOOL_DATABASE_BUDGET_SECONDS = 30
_TOOL_IDLE_TRANSACTION_TIMEOUT_MS = 10_000

_QUERY_WORKBOOK_ACTIONS = [
    "list_sheets",
    "read_range",
    "read_sheet_metadata",
    "read_formulas",
    "read_styles",
    "read_charts",
    "read_analysis_summary",
]


def _list_cursor_cipher() -> Fernet:
    key = hashlib.sha256(b"lodge:spreadsheet-list:v1\0" + settings.secret_key.encode()).digest()
    return Fernet(base64.urlsafe_b64encode(key))


def _workbook_revision(state: dict) -> str:
    encoded = json.dumps(state, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _validate_cells(state: dict) -> None:
    """Refuse a complete read if normalization would discard saved cells."""
    sheets = state.get("sheets", {})
    if not isinstance(sheets, dict):
        raise ValueError("Workbook sheets cannot be read completely.")
    for sheet in sheets.values():
        if not isinstance(sheet, dict):
            raise ValueError("Workbook sheet cannot be read completely.")
        cells = sheet.get("cellData", {})
        if not isinstance(cells, dict):
            raise ValueError("Workbook cells cannot be read completely.")
        for row, columns in cells.items():
            if not _valid_index(row, DEFAULT_WORKSHEET_ROW_COUNT) or not isinstance(columns, dict):
                raise ValueError("Workbook contains an invalid cell row.")
            if any(not _valid_index(column, DEFAULT_WORKSHEET_COLUMN_COUNT) for column in columns):
                raise ValueError("Workbook contains an invalid cell column.")


def _valid_index(value: object, limit: int) -> bool:
    return (
        isinstance(value, str)
        and value.isascii()
        and value.isdecimal()
        and len(value) <= len(str(limit - 1))
        and str(int(value)) == value
        and int(value) < limit
    )


def _server_backed(state: dict) -> bool:
    custom = state.get("custom") or {}
    lodge = custom.get("lodge") if isinstance(custom, dict) else None
    return isinstance(lodge, dict) and lodge.get("view_mode") == "server_backed"


def _server_backed_error() -> dict[str, str]:
    return {
        "error": (
            "This spreadsheet displays a server-backed data table; "
            "read the source table instead of the workbook preview."
        )
    }


def _preview_workbook(state_json: dict) -> dict[str, Any]:
    """Return a truncated, agent-friendly view of workbook state."""
    sheets = state_json.get("sheets") or {}
    if not isinstance(sheets, dict):
        return {"sheets": []}

    out_sheets: list[dict[str, Any]] = []
    for sheet_id, sheet in sheets.items():
        if not isinstance(sheet, dict):
            continue
        cell_data = sheet.get("cellData") or {}
        if not isinstance(cell_data, dict):
            cell_data = {}
        try:
            row_keys = sorted(cell_data.keys(), key=lambda k: int(str(k)))
        except (TypeError, ValueError):
            row_keys = list(cell_data.keys())
        truncated = len(row_keys) > _MAX_PREVIEW_ROWS
        slice_keys = row_keys[:_MAX_PREVIEW_ROWS]
        rows_preview = {k: cell_data[k] for k in slice_keys}
        out_sheets.append(
            {
                "id": sheet_id,
                "name": sheet.get("name") or sheet_id,
                "rowCount": sheet.get("rowCount"),
                "columnCount": sheet.get("columnCount"),
                "cellData": rows_preview,
                "truncated": truncated,
            }
        )
    return {"sheets": out_sheets, "sheetOrder": list(state_json.get("sheetOrder") or [])}


class QuerySpreadsheetWorkspaceTool(Tool):
    """Read-only access to spreadsheet workspaces in the current project."""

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
        return "query_spreadsheet_workspace"

    def schema(self) -> dict:
        return {
            "name": self.name(),
            "description": (
                "Read-only access to spreadsheet workspaces. "
                "Actions: 'list' returns a page of project workspaces with id, name, "
                "data_source_id and source_document_id; 'read' returns one "
                "workspace's metadata; 'read_state' returns a truncated workbook preview "
                f"(up to {_MAX_PREVIEW_ROWS} rows per sheet). Workbook "
                "query actions include list_sheets, read_range, "
                "read_sheet_metadata, read_formulas, read_styles, "
                "read_charts, and read_analysis_summary. list_sheets includes used cell "
                "bounds and a revision; pass expected_revision to range reads and verify "
                "the revision after paging to avoid mixing saved workbook versions. "
                "For read_formulas and read_styles, pass page_size (up to 10000) "
                "inside input; follow next_offset using offset inside input and "
                "expected_revision from the first response. "
                "For list, follow next_cursor while has_more is true."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["list", "read", "read_state", *_QUERY_WORKBOOK_ACTIONS],
                    },
                    "workspace_id": {"type": "string"},
                    "input": {
                        "type": "object",
                        "description": "Optional action-specific query payload.",
                    },
                    "sheet_id": {"type": "string"},
                    "range": {
                        "description": "A1 string or Univer range object for read_range.",
                    },
                    "expected_revision": {
                        "type": "string",
                        "description": "Reject the query if the saved workbook has changed.",
                    },
                    "limit": {"type": "integer", "minimum": 1, "maximum": _MAX_LIST_PAGE},
                    "cursor": {
                        "type": "string",
                        "maxLength": 1024,
                        "description": "The previous list next_cursor.",
                    },
                },
                "required": ["action"],
            },
        }

    async def execute(self, tool_input: dict) -> Any:
        from backend.core.agent.supervised_reads.process_runner import ReaderLimitError
        from backend.core.agent.supervised_reads.process_runtime import execute_isolated_reader
        from backend.core.spreadsheets.workbook_action_types import SpreadsheetReadLimitError

        try:
            return await execute_isolated_reader(
                session_factory=self._session_factory,
                project_id=self._project_id,
                user_id=self._user_id,
                fallback_workspace_id=self._fallback_workspace_id,
                auth_user=self._auth_user,
                arguments=tool_input,
            )
        except (ReaderLimitError, SpreadsheetReadLimitError) as err:
            return {"error": str(err), "code": "spreadsheet_read_limit"}
        except Exception as err:
            return {"error": str(err)}

    def _execute_sync(self, tool_input: dict) -> Any:
        with statement_budget(
            statement_ms=_TOOL_STATEMENT_TIMEOUT_MS,
            total_seconds=_TOOL_DATABASE_BUDGET_SECONDS,
            idle_transaction_ms=_TOOL_IDLE_TRANSACTION_TIMEOUT_MS,
        ):
            return self._execute_budgeted(tool_input)

    def _execute_budgeted(self, tool_input: dict) -> Any:
        validate_workbook_action_shape(tool_input)
        with self._session_factory() as session:
            require_project_capabilities(
                session,
                self._project_id,
                self._auth_user,
                "asset.read.metadata",
                action="read spreadsheet workspaces",
            )
        action = (tool_input.get("action") or "").strip()
        if action == "list":
            return self._list(tool_input)
        ws_id_str = tool_input.get("workspace_id") or self._fallback_workspace_id
        if not ws_id_str:
            return {"error": "workspace_id is required for this action"}
        try:
            ws_id = uuid.UUID(str(ws_id_str))
        except (TypeError, ValueError):
            return {"error": f"workspace_id is not a valid uuid: {ws_id_str!r}"}
        if action == "read":
            return self._read(ws_id)
        if action == "read_state":
            return self._read_state(ws_id)
        if action in _QUERY_WORKBOOK_ACTIONS:
            return self._query_workbook_action(ws_id, tool_input)
        return {"error": f"unknown action: {action!r}"}

    def _list(self, tool_input: dict[str, Any]) -> dict[str, Any]:
        limit = tool_input.get("limit", _MAX_LIST_PAGE)
        if (
            isinstance(limit, bool)
            or not isinstance(limit, int)
            or not 1 <= limit <= _MAX_LIST_PAGE
        ):
            raise ValueError(f"limit must be between 1 and {_MAX_LIST_PAGE}")
        cursor = tool_input.get("cursor")
        if cursor is not None:
            try:
                if not isinstance(cursor, str) or len(cursor) > 1024 or self._auth_user is None:
                    raise ValueError
                decoded = json.loads(_list_cursor_cipher().decrypt(cursor.encode("ascii")))
                if (
                    not isinstance(decoded, dict)
                    or decoded.get("purpose") != "spreadsheet-list-v1"
                    or decoded.get("project") != str(self._project_id)
                    or decoded.get("user") != self._auth_user.user_id
                ):
                    raise ValueError
                cursor = uuid.UUID(decoded["last"])
            except (InvalidToken, KeyError, TypeError, ValueError, UnicodeError):
                raise ValueError("invalid workbook list cursor") from None
        columns = [
            "id",
            "name",
            "data_source_kind",
            "data_source_id",
            "source_document_id",
            "archived",
        ]
        with (
            self._session_factory() as s,
            agent_asset_read_scope(s, self._project_id, self._auth_user, "Project not found"),
        ):
            statement = (
                select(SpreadsheetWorkspace)
                .options(defer(cast(Any, SpreadsheetWorkspace.state_json)))
                .where(
                    SpreadsheetWorkspace.project_id == self._project_id,
                    col(SpreadsheetWorkspace.archived_at).is_(None),
                    agent_asset_operation_visible(
                        self._project_id,
                        AssetKind.SPREADSHEET_WORKSPACE,
                        col(SpreadsheetWorkspace.id),
                    ),
                )
                .order_by(col(SpreadsheetWorkspace.id))
                .limit(limit + 1)
            )
            if cursor is not None:
                statement = statement.where(col(SpreadsheetWorkspace.id) > cursor)
            candidates = list(s.scalars(statement).all())
            has_more = len(candidates) > limit
            page = candidates[:limit]
            rows = admitted_agent_assets(
                s,
                project_id=self._project_id,
                asset_kind=AssetKind.SPREADSHEET_WORKSPACE,
                rows=page,
                user=self._auth_user,
            )
            row_payloads = [
                {
                    "id": str(r.id),
                    "name": r.name,
                    "data_source_kind": r.data_source_kind,
                    "data_source_id": (str(r.data_source_id) if r.data_source_id else None),
                    "source_document_id": (
                        str(r.source_document_id) if r.source_document_id else None
                    ),
                    "archived": r.archived_at is not None,
                }
                for r in rows
            ]
            return {
                "render_hint": "table",
                "columns": columns,
                "rows": row_payloads,
                "row_count": len(row_payloads),
                "has_more": has_more,
                "next_cursor": (
                    _list_cursor_cipher()
                    .encrypt(
                        json.dumps(
                            {
                                "purpose": "spreadsheet-list-v1",
                                "project": str(self._project_id),
                                "user": self._auth_user.user_id,
                                "last": str(page[-1].id),
                            }
                        ).encode()
                    )
                    .decode()
                    if has_more and page and self._auth_user is not None
                    else None
                ),
            }

    def _read(self, ws_id: uuid.UUID) -> dict[str, Any]:
        with self._session_factory() as s:
            ws = self._resolve(s, ws_id)
            if isinstance(ws, dict):
                return ws
            state = ws.state_json or {}
            metadata = {
                "id": str(ws.id),
                "name": ws.name,
                "description": ws.description,
                "data_source_kind": ws.data_source_kind,
                "data_source_id": (str(ws.data_source_id) if ws.data_source_id else None),
                "source_document_id": (
                    str(ws.source_document_id) if ws.source_document_id else None
                ),
                "sheet_count": len(state.get("sheets") or {}),
            }
        return {**metadata, "revision": _workbook_revision(state)}

    def _read_state(self, ws_id: uuid.UUID) -> dict[str, Any]:
        with self._session_factory() as s:
            ws = self._resolve(s, ws_id)
            if isinstance(ws, dict):
                return ws
            state, workspace_id = ws.state_json or {}, str(ws.id)
        if _server_backed(state):
            return _server_backed_error()
        return {"id": workspace_id, **_preview_workbook(state)}

    def _query_workbook_action(
        self, ws_id: uuid.UUID, tool_input: dict[str, Any]
    ) -> dict[str, Any]:
        with self._session_factory() as s:
            ws = self._resolve(s, ws_id)
            if isinstance(ws, dict):
                return ws
            state, workspace_id, workspace_name = ws.state_json or {}, str(ws.id), ws.name
        if _server_backed(state):
            return _server_backed_error()
        if tool_input.get("action") in {
            "list_sheets",
            "read_range",
            "read_formulas",
            "read_styles",
        }:
            _validate_cells(state)
        revision = _workbook_revision(state)
        expected = tool_input.get("expected_revision")
        if expected is not None and expected != revision:
            return {"error": "The saved workbook changed during reading. Refresh and try again."}
        result = SpreadsheetWorkbookActionService(
            workspace_id=workspace_id, workbook_name=workspace_name
        ).query(state, tool_input)
        if tool_input.get("action") == "list_sheets" and "sheets" in result:
            saved_sheets = state.get("sheets") or {}
            for sheet in result["sheets"]:
                saved = saved_sheets.get(sheet["id"], {})
                rows, columns = cell_data_bounds(saved.get("cellData"))
                sheet.update(usedRowCount=rows, usedColumnCount=columns)
        return {"id": workspace_id, "revision": revision, **result}

    def _resolve(self, session, ws_id: uuid.UUID):
        ws = session.get(SpreadsheetWorkspace, ws_id)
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

    def is_read_only(self) -> bool:
        return True
