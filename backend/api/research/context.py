"""Workspace-tab prompt context helpers for research conversations."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlmodel import col, select

from backend.core.agent.workspace_capabilities import (
    TabSummary,
    get_capability_by_kind,
)
from backend.core.ontology.branch_scope import exact_branch_scope_clause
from backend.models.communications.conversations import Conversation, ConversationWorkspaceTab
from backend.models.pipelines.definitions import ManagedPipelineDefinition
from backend.models.workspaces.snapshots import WorkspaceSnapshot


@dataclass
class WorkspaceTabsContext:
    """Aggregated view of a conversation's open tabs for the agent.

    Shaped to back two prompt regions at once:

    - ``tabs`` drives the new [Open workspace tabs] block (one line
      per open tab, with a per-kind summary).
    - ``active_full_state`` is the same flat dict the legacy
      single-pointer code returned, kept so ``build_system_prompt``'s
      [Current workspace state] block doesn't change shape.

    ``active_workspace_id`` / ``active_workspace_kind`` are forwarded
    to ``build_agent_context`` so per-kind control tools resolve
    against the right target.
    """

    tabs: list[TabSummary]
    active_tab_id: uuid.UUID | None
    active_workspace_id: str | None
    active_workspace_kind: str | None
    active_full_state: dict[str, object] | None


def _workspace_types_for_tool_manifest(ctx: WorkspaceTabsContext) -> list[str]:
    """The active workspace type whose control tools should be visible.

    Workspace kinds and agent-facing types now share one identifier.
    Inactive tabs remain listed in prompt context and their controls remain
    discoverable through ``tool_search``. Advertising every open tab's large
    control schema on every model turn made one app conversation pay for
    ontology, workflow, network, and spreadsheet controls it was not using.
    """
    if ctx.active_workspace_kind:
        return [ctx.active_workspace_kind]
    for tab in ctx.tabs:
        if tab.is_active:
            return [tab.workspace_kind]
    return []


def _build_active_full_state(
    workspace_kind: str,
    workspace_id: uuid.UUID,
    snapshot_state: dict,
) -> dict[str, object]:
    """Build the flat dict ``build_system_prompt`` consumes for the
    [Current workspace state] block. Mirrors the prior single-pointer
    shape so the prompt template doesn't need to fork."""
    workspace_id_str = str(workspace_id)
    ctx: dict[str, object] = {
        "workspace_type": workspace_kind,
        "workspace_kind": workspace_kind,
        "workspace_id": workspace_id_str,
        **snapshot_state,
    }
    if workspace_kind == "transform":
        ctx["transform_id"] = (
            snapshot_state.get("transform_id")
            or snapshot_state.get("transformId")
            or workspace_id_str
        )
    if workspace_kind == "workflow_automation":
        ctx["workflow_id"] = workspace_id_str
        ctx["definition_id"] = workspace_id_str
    return {k: v for k, v in ctx.items() if v}


def _conversation_workspace_context(
    session,
    conversation_id: uuid.UUID,
) -> WorkspaceTabsContext:
    """Read the conversation's open tabs + active-tab snapshot.

    Returns an empty context when no tabs are open. The active tab's
    full state is loaded as a flat dict; inactive tabs only carry a
    one-line ``summary`` to keep prompt budget small.
    """
    empty = WorkspaceTabsContext(
        tabs=[],
        active_tab_id=None,
        active_workspace_id=None,
        active_workspace_kind=None,
        active_full_state=None,
    )

    conv_row = session.get(Conversation, conversation_id)
    if conv_row is None:
        return empty

    open_tabs = list(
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
    if not open_tabs:
        return empty

    # Drop workflow-automation tabs whose backing definition has been archived.
    # Archive is supposed to close the tab (see delete_definition), but this
    # guards against archive paths that skip that cleanup and against the
    # mid-turn race where a tab was archived after this conversation's prompt
    # was built. Otherwise the agent keeps treating a deleted automation as an
    # open/active workspace.
    wa_workspace_ids = [
        t.workspace_id for t in open_tabs if t.workspace_kind == "workflow_automation"
    ]
    if wa_workspace_ids:
        archived_ids = set(
            session.execute(
                select(ManagedPipelineDefinition.id).where(
                    col(ManagedPipelineDefinition.id).in_(wa_workspace_ids),
                    col(ManagedPipelineDefinition.archived_at).is_not(None),
                )
            )
            .scalars()
            .all()
        )
        if archived_ids:
            open_tabs = [
                t
                for t in open_tabs
                if not (
                    t.workspace_kind == "workflow_automation" and t.workspace_id in archived_ids
                )
            ]
            if not open_tabs:
                return empty

    # Latest snapshot per (kind, workspace_id) for every open tab.
    # Single batched query via DISTINCT ON is cheaper than N separate
    # ``ORDER BY created_at DESC LIMIT 1`` queries when many tabs are
    # open. SQLAlchemy's distinct-on is Postgres-specific but the
    # workspace_snapshots table is Postgres-only anyway.
    pairs = [(t.workspace_kind, t.workspace_id) for t in open_tabs]
    snapshot_by_key: dict[tuple[str, uuid.UUID], dict] = {}
    if pairs:
        kinds = list({k for k, _ in pairs})
        ids = list({i for _, i in pairs})
        rows = (
            session.execute(
                select(WorkspaceSnapshot)
                .where(
                    col(WorkspaceSnapshot.workspace_kind).in_(kinds),
                    col(WorkspaceSnapshot.workspace_id).in_(ids),
                    exact_branch_scope_clause(WorkspaceSnapshot),
                )
                .order_by(
                    col(WorkspaceSnapshot.workspace_kind).asc(),
                    col(WorkspaceSnapshot.workspace_id).asc(),
                    col(WorkspaceSnapshot.created_at).desc(),
                )
            )
            .scalars()
            .all()
        )
        # Walk in (kind, id, created_at desc) order; first row per
        # (kind, id) wins. The where-clause overshoots (kinds and ids
        # are independent in_), but we only key by the actual
        # ``(kind, id)`` of each open tab so cross-product noise is
        # filtered out implicitly.
        for row in rows:
            key = (row.workspace_kind, row.workspace_id)
            if key not in snapshot_by_key:
                snapshot_by_key[key] = row.state if isinstance(row.state, dict) else {}

    active_tab_id = conv_row.active_tab_id
    active_tab = next((t for t in open_tabs if t.id == active_tab_id), None)
    if active_tab is None and open_tabs:
        # Fallback for legacy conversations whose ``active_tab_id`` got
        # nulled (e.g. by ``ON DELETE SET NULL`` after a close-of-
        # active that didn't repick): use the first open tab.
        active_tab = open_tabs[0]
        active_tab_id = active_tab.id

    tabs: list[TabSummary] = []
    for tab in open_tabs:
        cap = get_capability_by_kind(tab.workspace_kind)
        snapshot_state = snapshot_by_key.get((tab.workspace_kind, tab.workspace_id), {})
        if cap is not None and cap.summarize is not None:
            try:
                summary = cap.summarize(snapshot_state)
            except Exception:  # never let a malformed snapshot poison the prompt
                summary = "no state yet"
        else:
            summary = "no state yet"
        tabs.append(
            TabSummary(
                tab_id=tab.id,
                position=tab.position,
                workspace_kind=tab.workspace_kind,
                workspace_id=tab.workspace_id,
                is_active=(active_tab is not None and tab.id == active_tab.id),
                summary=summary,
            )
        )

    if active_tab is None:
        return WorkspaceTabsContext(
            tabs=tabs,
            active_tab_id=None,
            active_workspace_id=None,
            active_workspace_kind=None,
            active_full_state=None,
        )

    active_snapshot = snapshot_by_key.get((active_tab.workspace_kind, active_tab.workspace_id), {})
    return WorkspaceTabsContext(
        tabs=tabs,
        active_tab_id=active_tab.id,
        active_workspace_id=str(active_tab.workspace_id),
        active_workspace_kind=active_tab.workspace_kind,
        active_full_state=_build_active_full_state(
            active_tab.workspace_kind,
            active_tab.workspace_id,
            active_snapshot,
        ),
    )
