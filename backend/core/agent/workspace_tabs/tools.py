"""Agent-facing tools for managing the conversation's open workspace tabs.

Four core tools — always available regardless of conversation mode —
that let the agent navigate and mutate the conversation's tab strip:

- ``open_workspace_tab``: open an existing workspace as a tab, OR
  create-then-open a fresh workspace of a kind (the latter powers
  "make me a workspace").
- ``close_workspace_tab``: soft-close by workspace_id.
- ``switch_active_workspace``: flip the active-tab pointer. Required
  before invoking a per-kind control tool against a non-active tab.
- ``read_workspace_state``: return the latest snapshot of a non-active
  open tab without changing what's active.

The tools mirror the HTTP CRUD endpoints in ``backend/api/research/router.py``
but return tool-friendly dicts (no HTTPException). They share the
underlying ``conversation_workspace_tabs`` table and the same
position-renumber + active-fallback semantics, so the UI's view of
tabs and the agent's view stay consistent.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any, Optional

from sqlmodel import col, select

from backend.core.agent import permissions
from backend.core.agent.contracts import Tool
from backend.core.agent.workspace_tabs.state import (
    bump_and_repack_positions,
    canonicalize_ontology_tabs,
    list_open_tabs,
    load_conversation,
    resolve_tab_names,
    resolve_workspace_id,
    tab_dict,
    tab_is_accessible,
    tabs_state_dict,
)
from backend.core.auth.base import AuthUser
from backend.core.ontology.branch_scope import exact_branch_scope_clause
from backend.models.base import utcnow
from backend.models.communications.conversations import (
    MAX_OPEN_TABS_PER_CONVERSATION,
    WORKSPACE_KINDS,
    ConversationWorkspaceTab,
)
from backend.models.workspaces.snapshots import WorkspaceSnapshot

logger = logging.getLogger(__name__)

# Compatibility for internal callers that imported these helpers from this
# module before the tab-state helpers were split out.
_list_open_tabs = list_open_tabs
_load_conversation = load_conversation
_tabs_state_dict = tabs_state_dict


def _tab_for_workspace(session, conversation_id, workspace_id, active_tab_id):
    tabs = session.execute(
        select(ConversationWorkspaceTab)
        .where(
            ConversationWorkspaceTab.conversation_id == conversation_id,
            ConversationWorkspaceTab.workspace_id == workspace_id,
            col(ConversationWorkspaceTab.closed_at).is_(None),
        )
        .order_by(col(ConversationWorkspaceTab.position))
    ).scalars().all()
    return next((tab for tab in tabs if tab.id == active_tab_id), tabs[0] if tabs else None)


def _starting_point(session, kind: str, workspace_id: uuid.UUID) -> dict[str, Any]:
    """For an app nobody has edited, what it already holds, so none of it is written again."""
    if kind != "app":
        return {}
    from backend.core.agent.app_workspace.building_rules import STARTER_APP_RULE
    from backend.models.workspaces.app import AppWorkspace
    from backend.modules.app_workspaces.starter_source import starter_source

    app = session.get(AppWorkspace, workspace_id)
    if app is None or app.source_files != starter_source(app.name):
        return {}
    return {
        "starting_point": {
            "revision": app.revision,
            "files": sorted(app.source_files),
            "dependencies": dict(app.dependencies),
            "use": STARTER_APP_RULE,
        }
    }


class OpenWorkspaceTabTool(Tool):
    """Open or create-then-open a workspace as a tab.

    Idempotent on ``(workspace_kind, workspace_id)`` — opening an
    already-open workspace returns the existing tab (and flips active
    if asked). When ``workspace_id`` is omitted, creates a fresh blank
    workspace via the kind's registered factory, then opens it.
    """

    def __init__(
        self,
        session_factory,
        conversation_id: uuid.UUID,
        user_id: uuid.UUID,
        project_id: uuid.UUID,
        auth_user: Optional[AuthUser] = None,
    ):
        self._session_factory = session_factory
        self._conversation_id = conversation_id
        self._user_id = user_id
        self._project_id = project_id
        self._auth_user = auth_user

    def name(self) -> str:
        return "open_workspace_tab"

    def schema(self) -> dict:
        from .open_schema import OPEN_WORKSPACE_TAB_SCHEMA

        return OPEN_WORKSPACE_TAB_SCHEMA

    async def execute(self, tool_input: dict) -> Any:
        return self._execute_sync(tool_input)

    def _execute_sync(self, tool_input: dict) -> Any:
        kind = tool_input.get("workspace_kind")
        if kind not in WORKSPACE_KINDS:
            return {"error": f"invalid workspace_kind: {kind!r}"}
        set_active = bool(tool_input.get("set_active", True))
        label = tool_input.get("label")

        with self._session_factory() as session:
            conv = load_conversation(session, self._conversation_id)
            if conv is None:
                return {"error": "conversation not found"}
            workspace_id, err = resolve_workspace_id(
                session,
                self._conversation_id,
                kind,
                tool_input.get("workspace_id"),
                self._user_id,
                self._project_id,
                self._auth_user,
                label,
            )
            if err is not None:
                return {"error": err}
            assert workspace_id is not None  # err-or-id contract

            if kind == "ontology":
                canonicalize_ontology_tabs(
                    session, conv, list_open_tabs(session, self._conversation_id)
                )

            existing = session.execute(
                select(ConversationWorkspaceTab).where(
                    ConversationWorkspaceTab.conversation_id == self._conversation_id,
                    ConversationWorkspaceTab.workspace_kind == kind,
                    ConversationWorkspaceTab.workspace_id == workspace_id,
                    col(ConversationWorkspaceTab.closed_at).is_(None),
                )
            ).scalars().first()

            all_open_tabs = list_open_tabs(session, self._conversation_id)
            if existing is not None:
                tab = existing
                final_tabs = list_open_tabs(session, self._conversation_id, self._auth_user)
            else:
                if len(all_open_tabs) >= MAX_OPEN_TABS_PER_CONVERSATION:
                    return {
                        "error": (
                            f"this conversation already has "
                            f"{MAX_OPEN_TABS_PER_CONVERSATION} open tabs; "
                            "close one first"
                        )
                    }
                tab = ConversationWorkspaceTab(
                    conversation_id=self._conversation_id,
                    position=200000,  # parked outside renumber range
                    workspace_kind=kind,
                    workspace_id=workspace_id,
                )
                session.add(tab)
                session.flush()
                all_tabs = list(all_open_tabs) + [tab]
                bump_and_repack_positions(session, all_tabs, ordered_ids=[t.id for t in all_tabs])
                final_tabs = list_open_tabs(session, self._conversation_id, self._auth_user)

            if set_active:
                conv.active_tab_id = tab.id
                session.add(conv)

            session.commit()
            # Resolve names once and hand them to both serializers —
            # ``tab`` is a member of ``final_tabs``, so a second lookup
            # would query for names we already have.
            names = resolve_tab_names(session, final_tabs)
            return {
                "opened_tab": tab_dict(tab, conv.active_tab_id, names),
                **_starting_point(session, kind, workspace_id),
                **tabs_state_dict(session, conv, final_tabs, names),
            }

    def mutation_kind(self, tool_input: dict[str, Any]) -> str:
        # Agent run state, not project data: nothing here changes the
        # operator's entities, documents, tables, or automations, so it
        # never raises an approval prompt.
        return permissions.SESSION

    def preview(self, tool_input: dict[str, Any]) -> None:
        # SESSION calls are never gated, so there is nothing to show.
        # Declared explicitly rather than inherited: the registry
        # requires every mutating tool to state its position, so an
        # opt-out is visible here instead of inferred at startup.
        return None


class CloseWorkspaceTabTool(Tool):
    """Soft-close a tab. If it was the active tab, picks a fallback."""

    def __init__(
        self,
        session_factory,
        conversation_id: uuid.UUID,
        auth_user: AuthUser | None = None,
    ):
        self._session_factory = session_factory
        self._conversation_id = conversation_id
        self._auth_user = auth_user

    def name(self) -> str:
        return "close_workspace_tab"

    def schema(self) -> dict:
        return {
            "name": "close_workspace_tab",
            "description": (
                "Close an open tab by its workspace_id. The underlying "
                "workspace and its snapshot history aren't deleted — "
                "the tab is just removed from this conversation."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "workspace_id": {
                        "type": "string",
                        "description": "UUID of the workspace to close.",
                    },
                },
                "required": ["workspace_id"],
            },
        }

    async def execute(self, tool_input: dict) -> Any:
        return self._execute_sync(tool_input)

    def _execute_sync(self, tool_input: dict) -> Any:
        try:
            workspace_id = uuid.UUID(str(tool_input["workspace_id"]))
        except (KeyError, ValueError, AttributeError, TypeError):
            return {"error": "workspace_id must be a valid UUID"}

        with self._session_factory() as session:
            conv = load_conversation(session, self._conversation_id)
            if conv is None:
                return {"error": "conversation not found"}

            tab = _tab_for_workspace(
                session, self._conversation_id, workspace_id, conv.active_tab_id
            )
            if tab is None:
                open_ids = [
                    str(t.workspace_id)
                    for t in list_open_tabs(session, self._conversation_id, self._auth_user)
                ]
                return {
                    "error": (
                        f"workspace {workspace_id} is not open in this conversation; "
                        f"open: {open_ids}"
                    )
                }
            if self._auth_user is not None and not tab_is_accessible(session, tab, self._auth_user):
                return {"error": f"workspace {workspace_id} not found or not accessible"}

            was_active = conv.active_tab_id == tab.id
            closed_position = tab.position
            tab.closed_at = utcnow()
            tab.position = -1
            session.add(tab)
            session.flush()

            all_remaining = list_open_tabs(session, self._conversation_id)
            bump_and_repack_positions(session, all_remaining)
            remaining = list_open_tabs(session, self._conversation_id, self._auth_user)

            if was_active:
                fallback: Optional[ConversationWorkspaceTab] = None
                if remaining:
                    if closed_position < len(remaining):
                        fallback = remaining[closed_position]
                    else:
                        fallback = remaining[-1]
                conv.active_tab_id = fallback.id if fallback is not None else None
                session.add(conv)

            session.commit()
            return tabs_state_dict(session, conv, remaining)

    def mutation_kind(self, tool_input: dict[str, Any]) -> str:
        # Agent run state, not project data: nothing here changes the
        # operator's entities, documents, tables, or automations, so it
        # never raises an approval prompt.
        return permissions.SESSION

    def preview(self, tool_input: dict[str, Any]) -> None:
        # SESSION calls are never gated, so there is nothing to show.
        # Declared explicitly rather than inherited: the registry
        # requires every mutating tool to state its position, so an
        # opt-out is visible here instead of inferred at startup.
        return None


class SwitchActiveWorkspaceTool(Tool):
    """Flip the active-tab pointer to the tab matching ``workspace_id``."""

    def __init__(
        self,
        session_factory,
        conversation_id: uuid.UUID,
        auth_user: AuthUser | None = None,
    ):
        self._session_factory = session_factory
        self._conversation_id = conversation_id
        self._auth_user = auth_user

    def name(self) -> str:
        return "switch_active_workspace"

    def schema(self) -> dict:
        return {
            "name": "switch_active_workspace",
            "description": (
                "Make the tab for ``workspace_id`` the active tab. "
                "Required before calling a per-kind control_* tool "
                "against a non-active tab."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "workspace_id": {
                        "type": "string",
                        "description": "UUID of an open workspace tab.",
                    },
                },
                "required": ["workspace_id"],
            },
        }

    async def execute(self, tool_input: dict) -> Any:
        return self._execute_sync(tool_input)

    def _execute_sync(self, tool_input: dict) -> Any:
        try:
            workspace_id = uuid.UUID(str(tool_input["workspace_id"]))
        except (KeyError, ValueError, AttributeError, TypeError):
            return {"error": "workspace_id must be a valid UUID"}

        with self._session_factory() as session:
            conv = load_conversation(session, self._conversation_id)
            if conv is None:
                return {"error": "conversation not found"}

            tab = _tab_for_workspace(
                session, self._conversation_id, workspace_id, conv.active_tab_id
            )
            if tab is None:
                open_ids = [
                    str(t.workspace_id)
                    for t in list_open_tabs(session, self._conversation_id, self._auth_user)
                ]
                return {
                    "error": (
                        f"workspace {workspace_id} is not open in this conversation; "
                        f"call open_workspace_tab first. open: {open_ids}"
                    )
                }
            if self._auth_user is not None and not tab_is_accessible(session, tab, self._auth_user):
                return {"error": f"workspace {workspace_id} not found or not accessible"}

            conv.active_tab_id = tab.id
            session.add(conv)
            session.commit()
            return tabs_state_dict(
                session,
                conv,
                list_open_tabs(session, self._conversation_id, self._auth_user),
            )

    def mutation_kind(self, tool_input: dict[str, Any]) -> str:
        # Agent run state, not project data: nothing here changes the
        # operator's entities, documents, tables, or automations, so it
        # never raises an approval prompt.
        return permissions.SESSION

    def preview(self, tool_input: dict[str, Any]) -> None:
        # SESSION calls are never gated, so there is nothing to show.
        # Declared explicitly rather than inherited: the registry
        # requires every mutating tool to state its position, so an
        # opt-out is visible here instead of inferred at startup.
        return None


class ReadWorkspaceStateTool(Tool):
    """Return the latest snapshot for the active or a named open tab."""

    def __init__(
        self,
        session_factory,
        conversation_id: uuid.UUID,
        auth_user: AuthUser | None = None,
    ):
        self._session_factory = session_factory
        self._conversation_id = conversation_id
        self._auth_user = auth_user

    def name(self) -> str:
        return "read_workspace_state"

    def schema(self) -> dict:
        return {
            "name": "read_workspace_state",
            "description": (
                "Read the latest saved snapshot of an open workspace tab. "
                "Omit workspace_id to inspect the active tab. Supply an id to "
                "inspect a specific open tab. This is the only source of UI "
                "workspace state; an open tab does not otherwise define the task."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "workspace_id": {
                        "type": "string",
                        "description": (
                            "Optional UUID of an open workspace tab. Omit for the active tab."
                        ),
                    },
                },
                "required": [],
            },
        }

    async def execute(self, tool_input: dict) -> Any:
        return self._execute_sync(tool_input)

    def _execute_sync(self, tool_input: dict) -> Any:
        with self._session_factory() as session:
            conv = load_conversation(session, self._conversation_id)
            if conv is None:
                return {"error": "conversation not found"}
            raw_workspace_id = tool_input.get("workspace_id")
            if raw_workspace_id is None:
                active_tab = session.get(ConversationWorkspaceTab, conv.active_tab_id)
                if active_tab is None or active_tab.closed_at is not None:
                    return {"error": "this conversation has no active workspace tab"}
                workspace_id = active_tab.workspace_id
            else:
                try:
                    workspace_id = uuid.UUID(str(raw_workspace_id))
                except (ValueError, AttributeError, TypeError):
                    return {"error": "workspace_id must be a valid UUID"}

            tab = _tab_for_workspace(
                session, self._conversation_id, workspace_id, conv.active_tab_id
            )
            if tab is None:
                open_ids = [
                    str(t.workspace_id)
                    for t in list_open_tabs(session, self._conversation_id, self._auth_user)
                ]
                return {
                    "error": (
                        f"workspace {workspace_id} is not open in this conversation; "
                        f"call open_workspace_tab first. open: {open_ids}"
                    )
                }
            if self._auth_user is not None and not tab_is_accessible(session, tab, self._auth_user):
                return {"error": f"workspace {workspace_id} not found or not accessible"}

            latest = session.execute(
                select(WorkspaceSnapshot)
                .where(
                    WorkspaceSnapshot.workspace_kind == tab.workspace_kind,
                    WorkspaceSnapshot.workspace_id == tab.workspace_id,
                    exact_branch_scope_clause(WorkspaceSnapshot),
                )
                .order_by(col(WorkspaceSnapshot.created_at).desc())
                .limit(1)
            ).scalar_one_or_none()

            return {
                "workspace_kind": tab.workspace_kind,
                "workspace_id": str(tab.workspace_id),
                "state": latest.state if latest else None,
                "snapshot_at": latest.created_at.isoformat() if latest else None,
            }

    def is_read_only(self) -> bool:
        return True
