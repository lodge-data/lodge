"""Workspace tab routes for multi-workspace research conversations."""

from __future__ import annotations

import uuid
from typing import Optional, cast

from fastapi import APIRouter, Depends, HTTPException, status
from sqlmodel import col, select

from backend.api.auth import get_current_user
from backend.api.deps import get_session, parse_actor, verify_project_access
from backend.api.workspaces.snapshots import _resolve_workspace_project
from backend.core.agent.workspace_tabs.state import (
    canonicalize_ontology_tabs,
    resolve_tab_names,
    tab_to_read,
)
from backend.core.auth.base import AuthUser
from backend.models.base import utcnow
from backend.models.communications.conversations import (
    MAX_OPEN_TABS_PER_CONVERSATION,
    Conversation,
    ConversationWorkspaceTab,
    WorkspaceKind,
    WorkspaceTabActivate,
    WorkspaceTabCreate,
    WorkspaceTabReorder,
    WorkspaceTabsState,
)

router = APIRouter()


def _list_open_tabs(session, conversation_id: uuid.UUID) -> list[ConversationWorkspaceTab]:
    return list(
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


def _bump_and_repack_positions(
    session,
    tabs: list[ConversationWorkspaceTab],
    ordered_ids: Optional[list[uuid.UUID]] = None,
) -> None:
    """Renumber ``position`` to a contiguous ``0..N-1`` range.

    Two-phase to satisfy the partial unique index on
    ``(conversation_id, position)``: first shift every row well above
    the index range, flush, then renumber down. Naive in-place
    renumber violates the index when one row's new position equals
    another row's current position mid-transaction.

    When ``ordered_ids`` is supplied (the reorder endpoint), tabs are
    renumbered in that order; otherwise they're renumbered in current
    position order, which is the right thing for closes and inserts
    where the in-memory list already reflects the desired sequence.
    """
    if not tabs:
        return
    for t in tabs:
        t.position = t.position + 100000
        session.add(t)
    session.flush()

    if ordered_ids is not None:
        by_id = {t.id: t for t in tabs}
        ordered = [by_id[tid] for tid in ordered_ids]
    else:
        ordered = sorted(tabs, key=lambda r: r.position)

    for new_pos, t in enumerate(ordered):
        t.position = new_pos
        session.add(t)
    session.flush()


def _tabs_state(
    session,
    conv: Conversation,
    tabs: list[ConversationWorkspaceTab],
    user: AuthUser,
) -> WorkspaceTabsState:
    """Build the response DTO from an in-memory tabs list."""
    accessible_tabs: list[ConversationWorkspaceTab] = []
    for tab in tabs:
        try:
            _resolve_workspace_project(
                session, cast(WorkspaceKind, tab.workspace_kind), tab.workspace_id, user
            )
        except HTTPException:
            continue
        accessible_tabs.append(tab)
    accessible_ids = {tab.id for tab in accessible_tabs}
    active_tab_id = conv.active_tab_id if conv.active_tab_id in accessible_ids else None
    names = resolve_tab_names(session, accessible_tabs)
    return WorkspaceTabsState(
        tabs=[tab_to_read(t, active_tab_id, names) for t in accessible_tabs],
        active_tab_id=active_tab_id,
    )


def _load_conversation_for_owner(
    session,
    conversation_id: uuid.UUID,
    user: AuthUser,
    lock: bool = False,
) -> Conversation:
    """Load the conversation owned by ``user`` or raise 404.

    With ``lock=True`` takes a row-level ``FOR UPDATE`` lock so
    concurrent tab mutations on the same conversation serialize. The
    partial unique index on ``(conversation_id, position)`` would
    otherwise be violated by two opens picking the same end slot.
    """
    stmt = select(Conversation).where(Conversation.id == conversation_id)
    if lock:
        stmt = stmt.with_for_update()
    conv = session.execute(stmt).scalar_one_or_none()
    if conv is None or conv.user_id != parse_actor(user):
        raise HTTPException(status_code=404, detail="Conversation not found")
    verify_project_access(session, conv.project_id, user, capability="agent.use")
    return conv


@router.get(
    "/conversations/{conversation_id}/tabs",
    response_model=WorkspaceTabsState,
)
def list_conversation_tabs(
    conversation_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> WorkspaceTabsState:
    """List a conversation's open tabs in position order, with the
    active-tab pointer."""
    with get_session() as session:
        conv = _load_conversation_for_owner(session, conversation_id, user)
        return _tabs_state(session, conv, _list_open_tabs(session, conv.id), user)


@router.post(
    "/conversations/{conversation_id}/tabs",
    response_model=WorkspaceTabsState,
    status_code=status.HTTP_201_CREATED,
)
def open_conversation_tab(
    conversation_id: uuid.UUID,
    body: WorkspaceTabCreate,
    user: AuthUser = Depends(get_current_user),
) -> WorkspaceTabsState:
    """Open a workspace as a new tab in this conversation.

    Idempotent on ``(workspace_kind, workspace_id)``: if a non-closed
    tab already references this workspace, return state unchanged
    (with ``set_active`` still flipping the active pointer if asked). An
    explicit ``new_tab`` opens another view of the project Data Map.
    The workspace_id is gated through the same project-access check
    used by the snapshot loader, so callers can't probe other
    projects' workspace ids.
    """
    with get_session() as session:
        conv = _load_conversation_for_owner(session, conversation_id, user, lock=True)

        # Project-access gate on the target workspace. The snapshot
        # resolver enforces project membership and the personal-
        # publication owner check; mirror its 404 contract on failure
        # so we don't leak the existence of cross-project workspaces.
        try:
            workspace_project_id = _resolve_workspace_project(
                session, body.workspace_kind, body.workspace_id, user
            )
        except HTTPException:
            raise HTTPException(status_code=404, detail="Workspace not found")
        if workspace_project_id != conv.project_id:
            raise HTTPException(status_code=404, detail="Workspace not found")

        if body.workspace_kind == "ontology":
            body.workspace_id = workspace_project_id
            canonicalize_ontology_tabs(session, conv, _list_open_tabs(session, conversation_id))

        existing = session.execute(
            select(ConversationWorkspaceTab).where(
                ConversationWorkspaceTab.conversation_id == conversation_id,
                ConversationWorkspaceTab.workspace_kind == body.workspace_kind,
                ConversationWorkspaceTab.workspace_id == body.workspace_id,
                col(ConversationWorkspaceTab.closed_at).is_(None),
            )
        ).scalars().first()
        if body.new_tab and body.workspace_kind == "ontology":
            existing = None

        if existing is not None:
            tab = existing
            final_tabs = _list_open_tabs(session, conversation_id)
        else:
            open_tabs = _list_open_tabs(session, conversation_id)
            # Soft cap on open tabs per conversation. Mirrors the cap
            # in ``OpenWorkspaceTabTool`` so the agent can't bypass it
            # by going through the HTTP route. Picked to balance "the
            # user never legitimately needs more" with "an adversarial
            # client can't fill the table." 422 (not 400) so clients
            # can render a domain-aware "close a tab first" message.
            if len(open_tabs) >= MAX_OPEN_TABS_PER_CONVERSATION:
                raise HTTPException(
                    status_code=422,
                    detail=(
                        f"Conversation already has "
                        f"{MAX_OPEN_TABS_PER_CONVERSATION} open tabs; "
                        "close one before opening another."
                    ),
                )
            requested_pos = body.position
            if requested_pos is None or requested_pos > len(open_tabs):
                target_index = len(open_tabs)
            else:
                target_index = max(0, int(requested_pos))

            # Stash the new tab at a non-colliding starting position
            # (>= 100000, outside the renumber range) so it survives the
            # bump phase below, then participates in the renumber.
            tab = ConversationWorkspaceTab(
                conversation_id=conversation_id,
                position=200000,
                workspace_kind=body.workspace_kind,
                workspace_id=body.workspace_id,
            )
            session.add(tab)
            session.flush()  # populate tab.id

            all_tabs = list(open_tabs)
            all_tabs.insert(target_index, tab)
            _bump_and_repack_positions(session, all_tabs, ordered_ids=[t.id for t in all_tabs])
            final_tabs = all_tabs

        if body.set_active:
            conv.active_tab_id = tab.id
            session.add(conv)

        session.commit()
        # Build response from the in-memory tabs list rather than a
        # second SELECT — the helper's flushes have synced positions
        # back to the same Python objects.
        return _tabs_state(session, conv, final_tabs, user)


@router.delete(
    "/conversations/{conversation_id}/tabs/{tab_id}",
    response_model=WorkspaceTabsState,
)
def close_conversation_tab(
    conversation_id: uuid.UUID,
    tab_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> WorkspaceTabsState:
    """Close a tab.

    Soft-deletes (``closed_at = now()``) so the same workspace can
    re-enter the conversation later via a fresh row, and the snapshot
    history at ``(workspace_kind, workspace_id)`` stays addressable.
    Repacks remaining open tabs so positions are contiguous. If the
    closed tab was active, picks a fallback: tab now at the same slot,
    else the previous slot, else NULL.
    """
    with get_session() as session:
        conv = _load_conversation_for_owner(session, conversation_id, user, lock=True)
        tab = session.get(ConversationWorkspaceTab, tab_id)
        if tab is None or tab.conversation_id != conversation_id or tab.closed_at is not None:
            raise HTTPException(status_code=404, detail="Tab not found")
        # Closing only changes the caller's conversation. An unavailable target
        # must not prevent its owner from removing the reference.
        was_active = conv.active_tab_id == tab.id
        closed_position = tab.position
        tab.closed_at = utcnow()
        # Park the closed row at -1 so the partial unique index ignores
        # it (closed_at IS NOT NULL filters it out anyway, but a sane
        # parked value keeps debug queries readable).
        tab.position = -1
        session.add(tab)
        session.flush()

        remaining = _list_open_tabs(session, conversation_id)
        _bump_and_repack_positions(session, remaining)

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
        return _tabs_state(session, conv, remaining, user)


@router.patch(
    "/conversations/{conversation_id}/tabs/active",
    response_model=WorkspaceTabsState,
)
def set_active_conversation_tab(
    conversation_id: uuid.UUID,
    body: WorkspaceTabActivate,
    user: AuthUser = Depends(get_current_user),
) -> WorkspaceTabsState:
    """Switch the active tab pointer to ``body.tab_id``."""
    with get_session() as session:
        conv = _load_conversation_for_owner(session, conversation_id, user, lock=True)
        tab = session.get(ConversationWorkspaceTab, body.tab_id)
        if tab is None or tab.conversation_id != conversation_id or tab.closed_at is not None:
            raise HTTPException(status_code=404, detail="Tab not found")
        try:
            _resolve_workspace_project(
                session,
                cast(WorkspaceKind, tab.workspace_kind),
                tab.workspace_id,
                user,
            )
        except HTTPException:
            raise HTTPException(status_code=404, detail="Tab not found")
        conv.active_tab_id = tab.id
        session.add(conv)
        session.commit()
        return _tabs_state(session, conv, _list_open_tabs(session, conversation_id), user)


@router.patch(
    "/conversations/{conversation_id}/tabs/order",
    response_model=WorkspaceTabsState,
)
def reorder_conversation_tabs(
    conversation_id: uuid.UUID,
    body: WorkspaceTabReorder,
    user: AuthUser = Depends(get_current_user),
) -> WorkspaceTabsState:
    """Reorder client-known tabs while preserving concurrent tab changes."""
    with get_session() as session:
        conv = _load_conversation_for_owner(session, conversation_id, user, lock=True)
        open_tabs = _list_open_tabs(session, conversation_id)
        requested = list(body.ordered_tab_ids)
        if len(set(requested)) != len(requested):
            raise HTTPException(
                status_code=422,
                detail="ordered_tab_ids must not contain duplicates",
            )
        open_ids = {tab.id for tab in open_tabs}
        requested_open = [tab_id for tab_id in requested if tab_id in open_ids]
        requested_open_ids = set(requested_open)
        requested_iter = iter(requested_open)
        reconciled = [
            next(requested_iter) if tab.id in requested_open_ids else tab.id for tab in open_tabs
        ]
        _bump_and_repack_positions(session, open_tabs, ordered_ids=reconciled)
        session.commit()
        # ``open_tabs`` is still by the old position. Reorder the in-memory
        # list so the response matches the commit without another SELECT.
        by_id = {t.id: t for t in open_tabs}
        return _tabs_state(session, conv, [by_id[tid] for tid in reconciled], user)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
