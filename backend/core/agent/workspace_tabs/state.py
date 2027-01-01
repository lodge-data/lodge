"""Shared state helpers for agent workspace-tab tools."""

from __future__ import annotations

import uuid
from typing import Any, Optional

from fastapi import HTTPException
from sqlmodel import col, select

from backend.api.workspaces.snapshots import _resolve_workspace_project
from backend.core.agent.workspace_capabilities import get_capability_by_kind
from backend.core.auth.base import AuthUser
from backend.core.registry import get_workspace_module_by_kind
from backend.models.communications.conversations import (
    Conversation,
    ConversationWorkspaceTab,
    WorkspaceTabRead,
)

_MAX_AGENT_LABEL_LEN = 200


def list_open_tabs(
    session,
    conversation_id: uuid.UUID,
    auth_user: AuthUser | None = None,
) -> list[ConversationWorkspaceTab]:
    tabs = list(
        session.execute(
            select(ConversationWorkspaceTab)
            .where(
                ConversationWorkspaceTab.conversation_id == conversation_id,
                col(ConversationWorkspaceTab.closed_at).is_(None),
            )
            .order_by(col(ConversationWorkspaceTab.position).asc())
        )
        .scalars()
        .all()
    )
    if auth_user is None:
        return tabs
    return [tab for tab in tabs if tab_is_accessible(session, tab, auth_user)]


def tab_is_accessible(
    session,
    tab: ConversationWorkspaceTab,
    auth_user: AuthUser,
) -> bool:
    try:
        _resolve_workspace_project(
            session,
            tab.workspace_kind,  # type: ignore[arg-type]
            tab.workspace_id,
            auth_user,
        )
    except Exception:
        return False
    return True


def bump_and_repack_positions(
    session,
    tabs: list[ConversationWorkspaceTab],
    ordered_ids: Optional[list[uuid.UUID]] = None,
) -> None:
    """Two-phase renumber for the open-tab partial unique index."""
    if not tabs:
        return
    for tab in tabs:
        tab.position = tab.position + 100000
        session.add(tab)
    session.flush()
    if ordered_ids is not None:
        by_id = {tab.id: tab for tab in tabs}
        ordered = [by_id[tab_id] for tab_id in ordered_ids]
    else:
        ordered = sorted(tabs, key=lambda row: row.position)
    for new_pos, tab in enumerate(ordered):
        tab.position = new_pos
        session.add(tab)
    session.flush()


def canonicalize_ontology_tabs(
    session, conv: Conversation, tabs: list[ConversationWorkspaceTab]
) -> None:
    for tab in tabs:
        if tab.workspace_kind == "ontology" and tab.workspace_id != conv.project_id:
            tab.workspace_id = conv.project_id
            session.add(tab)
    session.flush()


def resolve_tab_names(
    session,
    tabs: list[ConversationWorkspaceTab],
) -> dict[tuple[str, uuid.UUID], str]:
    """Display names for the workspaces ``tabs`` point at.

    Reuses the lineage graph's batch asset-name resolver: every
    :class:`WorkspaceModule` is an ``AssetModule``, so a workspace kind
    maps to an ``AssetKind`` and the existing per-kind
    ``model_loader``/``name_column`` lookup answers this exact
    question. One query per distinct kind, and a new workspace kind
    gets named tabs the day it registers.

    Blank names are dropped rather than returned as ``""`` so the
    client falls back to the workspace-kind label.

    The resolver is imported lazily: the lineage graph package pulls in
    enough of the API surface to close an import cycle back through
    this module.
    """
    from backend.modules.lineage.asset_names import load_asset_names

    modules = {}
    for tab in tabs:
        module = get_workspace_module_by_kind(tab.workspace_kind)
        if module is not None:
            modules[tab.workspace_kind] = module
    if not modules:
        return {}

    names: dict[tuple[str, uuid.UUID], str] = {
        (tab.workspace_kind, tab.workspace_id): module.tab_name
        for tab in tabs
        if (module := modules.get(tab.workspace_kind)) is not None and module.tab_name
    }

    asset_names = load_asset_names(
        session,
        [
            (modules[tab.workspace_kind].kind, tab.workspace_id)
            for tab in tabs
            if tab.workspace_kind in modules and modules[tab.workspace_kind].tab_name is None
        ],
    )
    for tab in tabs:
        module = modules.get(tab.workspace_kind)
        if module is None or module.tab_name is not None:
            continue
        name = (asset_names.get((module.kind, tab.workspace_id)) or "").strip()
        if name:
            names[(tab.workspace_kind, tab.workspace_id)] = name
    return names


def tab_to_read(
    tab: ConversationWorkspaceTab,
    active_tab_id: Optional[uuid.UUID],
    names: dict[tuple[str, uuid.UUID], str],
) -> WorkspaceTabRead:
    """Serialize one tab.

    Hand-built (not ``model_validate``) because ``is_active`` and
    ``workspace_name`` can't be derived from the tab row alone — the
    first needs the parent conversation's ``active_tab_id``, the second
    the target workspace's row.

    This is the ONE tab serializer: the HTTP routes return the model
    and the agent tools dump it, so a field added here can't reach the
    frontend down one path and not the other.
    """
    return WorkspaceTabRead(
        id=tab.id,
        conversation_id=tab.conversation_id,
        position=tab.position,
        workspace_kind=tab.workspace_kind,  # type: ignore[arg-type]
        workspace_id=tab.workspace_id,
        workspace_name=names.get((tab.workspace_kind, tab.workspace_id)),
        opened_at=tab.opened_at,
        is_active=(active_tab_id is not None and tab.id == active_tab_id),
    )


def tab_dict(
    tab: ConversationWorkspaceTab,
    active_tab_id: Optional[uuid.UUID],
    names: dict[tuple[str, uuid.UUID], str],
) -> dict[str, Any]:
    """JSON form of :func:`tab_to_read` for the agent tools' results."""
    return tab_to_read(tab, active_tab_id, names).model_dump(mode="json")


def tabs_state_dict(
    session,
    conv: Conversation,
    tabs: list[ConversationWorkspaceTab],
    names: Optional[dict[tuple[str, uuid.UUID], str]] = None,
) -> dict[str, Any]:
    """Tab strip payload for the agent tools' SSE result.

    Mirrors ``/research/.../tabs`` exactly — the frontend feeds both
    through the same ``hydrateFromServer``, so a tab opened by the
    agent must carry its workspace name just like one opened by click.
    Callers that already resolved ``names`` pass them in rather than
    paying for the lookup twice.
    """
    resolved = resolve_tab_names(session, tabs) if names is None else names
    return {
        "tabs": [tab_dict(tab, conv.active_tab_id, resolved) for tab in tabs],
        "active_tab_id": str(conv.active_tab_id) if conv.active_tab_id else None,
    }


def load_conversation(session, conversation_id: uuid.UUID) -> Optional[Conversation]:
    """Lock the conversation row for tab mutations."""
    return session.execute(
        select(Conversation).where(Conversation.id == conversation_id).with_for_update()
    ).scalar_one_or_none()


def _invalid_workspace_id_error(
    session,
    conversation_id: uuid.UUID,
    workspace_kind: str,
    workspace_id: Any,
) -> str:
    """Actionable message for a malformed workspace_id (incl. empty string)."""
    open_tabs = [
        f"{tab.workspace_kind}:{tab.workspace_id}"
        for tab in list_open_tabs(session, conversation_id)
    ]
    open_tabs_text = ", ".join(open_tabs) if open_tabs else "none"
    return (
        f"workspace_id {workspace_id!r} is not a valid UUID. Pass the UUID of an "
        "existing workspace (36 characters, format "
        "xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx), or omit workspace_id entirely to "
        f"create a new {workspace_kind} workspace. "
        f"Open tabs in this conversation (kind:workspace_id): {open_tabs_text}"
    )


def resolve_workspace_id(
    session,
    conversation_id: uuid.UUID,
    workspace_kind: str,
    workspace_id: Optional[str],
    user_id: uuid.UUID,
    project_id: uuid.UUID,
    auth_user: Optional[AuthUser],
    label: Optional[str],
) -> tuple[Optional[uuid.UUID], Optional[str]]:
    """Validate or create the workspace, return its UUID plus an error."""
    if workspace_kind == "ontology":
        from backend.modules.ontology.studio import resolve_studio_project

        if auth_user is None:
            return None, "agent tool not authenticated"
        try:
            resolved = resolve_studio_project(
                session,
                uuid.UUID(str(workspace_id or project_id)),
                auth_user,
                "ontology.workspace.read",
            )
        except (HTTPException, ValueError):
            return None, "The Data Map was not found or not accessible"
        if resolved.id != project_id:
            return None, "The Data Map was not found or not accessible"
        return project_id, None
    if workspace_id == "" and not any(
        tab.workspace_kind == workspace_kind for tab in list_open_tabs(session, conversation_id)
    ):
        # Some models fill every parameter, so an empty id is an omitted one.
        # With one open it may be that one that was meant, so that stays an error.
        workspace_id = None
    if workspace_id is not None:
        try:
            parsed = uuid.UUID(str(workspace_id))
        except (ValueError, AttributeError, TypeError):
            return None, _invalid_workspace_id_error(
                session,
                conversation_id,
                workspace_kind,
                workspace_id,
            )
        if auth_user is None:
            return None, "agent tool not authenticated; cannot open by workspace_id"
        try:
            _resolve_workspace_project(
                session,
                workspace_kind,  # type: ignore[arg-type]
                parsed,
                auth_user,
            )
        except Exception:
            return None, f"workspace {parsed} not found or not accessible"
        return parsed, None

    cap = get_capability_by_kind(workspace_kind)
    if cap is None or cap.create_default_workspace is None:
        return None, (
            f"kind {workspace_kind!r} doesn't support agent-driven creation; "
            "pass an existing workspace_id"
        )
    safe_label = label[:_MAX_AGENT_LABEL_LEN] if isinstance(label, str) else None
    try:
        new_id = cap.create_default_workspace(session, project_id, user_id, safe_label)
    except Exception as exc:  # noqa: BLE001 - surface a clean error, don't crash the tool
        return None, f"could not create {workspace_kind} workspace: {exc}"
    return new_id, None
