"""Conversation message read/delete/truncate routes for the research API."""

from __future__ import annotations

import asyncio
import hashlib
import uuid
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Response, status
from sqlmodel import col, delete, select

from backend.api.auth import get_current_user
from backend.api.deps import get_session, parse_actor, verify_project_access
from backend.api.research.contracts import ResumeGoalRequest
from backend.api.research.message_helpers import (
    TURN_IN_PROGRESS_KEY,
    _load_message_for_owner,
)
from backend.api.research.run_manager import run_manager
from backend.core.agent.goal_state import load_goal, public_goal, resume_goal
from backend.core.agent.loop.ui_payload import bound_ui_tool_result
from backend.core.auth.base import AuthUser
from backend.models.communications.agent_goals import ConversationAgentGoal
from backend.models.communications.conversations import (
    INTERNAL_MESSAGE_METADATA_KEYS,
    Conversation,
    Message,
    MessageRead,
)

router = APIRouter()

# Salted into the transcript ETag: bump whenever the serialized projection
# changes shape (bounding caps, stripped metadata keys) — the row state
# alone cannot see a code change, and without this a deploy that changes
# the projection keeps 304-ing stale cached bodies until a row happens to
# change.
_TRANSCRIPT_PROJECTION_VERSION = "1"


@router.get("/conversations/{conversation_id}/goal")
def get_conversation_goal(
    conversation_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> dict | None:
    """Return durable goal status, progress, and usage for the conversation."""
    actor_id = parse_actor(user)
    with get_session() as session:
        conv = session.get(Conversation, conversation_id)
        if conv is None or conv.user_id != actor_id:
            raise HTTPException(status_code=404, detail="Conversation not found")
        verify_project_access(session, conv.project_id, user, capability="agent.use")
        return public_goal(load_goal(session, conversation_id))


@router.post("/conversations/{conversation_id}/goal/resume")
def resume_conversation_goal(
    conversation_id: uuid.UUID,
    body: ResumeGoalRequest,
    user: AuthUser = Depends(get_current_user),
) -> dict:
    """Resume a non-terminal goal; limited budgets require an explicit increase."""
    actor_id = parse_actor(user)
    with get_session() as session:
        conv = session.get(Conversation, conversation_id)
        if conv is None or conv.user_id != actor_id:
            raise HTTPException(status_code=404, detail="Conversation not found")
        verify_project_access(session, conv.project_id, user, capability="agent.use")
        try:
            goal = resume_goal(
                session,
                conversation_id=conversation_id,
                additional_token_budget=body.additional_token_budget,
            )
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {"goal": public_goal(goal)}


@router.post("/conversations/{conversation_id}/clear")
async def clear_conversation_context(
    conversation_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> dict[str, bool]:
    """Clear chat transcript and agent context without deleting workspace tabs."""
    actor_id = parse_actor(user)
    with get_session() as session:
        conv = session.get(Conversation, conversation_id)
        if conv is None or conv.user_id != actor_id:
            raise HTTPException(status_code=404, detail="Conversation not found")
        verify_project_access(session, conv.project_id, user, capability="agent.use")

    # Stop any in-progress run and wait for it to finish persisting before
    # deleting. The run's finally writes a new assistant message (with the full
    # LLM context) after it stops; is_active flips false only once that finally
    # has run, so waiting until inactive guarantees the delete sweeps the run's
    # final write. Without this the run re-persists the context after Clear and
    # the next reload resurrects it. The wait is its own step so we do not hold a
    # DB session open across it.
    await run_manager.cancel(conversation_id)
    deadline = 12.0
    while deadline > 0 and await run_manager.is_active(conversation_id):
        await asyncio.sleep(0.25)
        deadline -= 0.25
    if await run_manager.is_active(conversation_id):
        # Wiping while the run persists would delete the operator's messages
        # and then let the run resurrect its own context - the worst of both.
        raise HTTPException(
            status_code=409,
            detail=("The agent run is still stopping; try Clear again in a few seconds."),
        )

    with get_session() as session:
        # Re-fetch and re-authorize in the mutation transaction because project
        # membership may change while the run is stopping.
        conv = session.get(Conversation, conversation_id)
        if conv is None or conv.user_id != actor_id:
            raise HTTPException(status_code=404, detail="Conversation not found")
        verify_project_access(session, conv.project_id, user, capability="agent.use")

        session.exec(  # type: ignore[call-overload]
            delete(Message).where(col(Message.conversation_id) == conversation_id)
        )
        session.exec(  # type: ignore[call-overload]
            delete(ConversationAgentGoal).where(
                col(ConversationAgentGoal.conversation_id) == conversation_id
            )
        )
        conv.agent_plan_state = None
        from sqlalchemy.orm.attributes import flag_modified

        flag_modified(conv, "agent_plan_state")
        session.add(conv)
        session.commit()
        return {"ok": True}


def _checkpoint_index(msgs: list[Message]) -> int | None:
    """Where the unfinished turn is, with only messages steered into it after it."""
    for index in range(len(msgs) - 1, -1, -1):
        metadata = msgs[index].metadata_json or {}
        if msgs[index].role == "assistant":
            return index if metadata.get(TURN_IN_PROGRESS_KEY) else None
        if not metadata.get("steering"):
            return None
    return None


@router.get("/conversations/{conversation_id}", response_model=list[MessageRead])
async def get_conversation_messages(
    conversation_id: uuid.UUID,
    if_none_match: str | None = Header(default=None, alias="If-None-Match"),
    user: AuthUser = Depends(get_current_user),
) -> Response:
    actor_id = parse_actor(user)
    with get_session() as session:
        conv = session.get(Conversation, conversation_id)
        # Ownership check matches the pattern in ``stream_research`` --
        # per-user conversations must not leak to a shared-project admin.
        if conv is None or conv.user_id != actor_id:
            raise HTTPException(status_code=404, detail="Conversation not found")
        verify_project_access(session, conv.project_id, user, capability="agent.use")

        msgs = list(
            session.exec(
                select(Message)
                .where(Message.conversation_id == conversation_id)
                .order_by(col(Message.created_at).asc())
            ).all()
        )
    # The latest assistant message still flagged in-progress is a durability
    # checkpoint of the CURRENT turn. While its run is alive, the live stream
    # (or attach replay) is already rendering that content, so returning the
    # row too would double-render it on reload. Once the run is dead --
    # deploy, reload, crash -- the checkpoint IS the transcript, and
    # returning it is the whole point: the operator keeps everything that
    # streamed up to the last checkpoint instead of losing the turn. Messages
    # sent to the running turn sort after it, so it is not always the last row.
    running = _checkpoint_index(msgs)
    if running is not None and await run_manager.is_active(conversation_id):
        del msgs[running]

    # Transcript responses average megabytes (research_events dominate), and
    # the pane refetches on every open. The validator must reflect everything
    # that changes the rendered response: row count, the newest row edit
    # (updated_at moves on checkpoint rewrites, not just appends), and the
    # in-progress-drop decision above (the same rows serialize differently
    # around a run boundary).
    latest_updated = max((str(m.updated_at) for m in msgs), default="")
    etag = (
        'W/"'
        + hashlib.sha256(f"{conversation_id}:{len(msgs)}:{latest_updated}".encode()).hexdigest()[
            :32
        ]
        + '"'
    )
    if isinstance(if_none_match, str) and if_none_match.strip() == etag:
        return Response(status_code=304, headers={"ETag": etag})

    payload = [_public_message_read(message) for message in msgs]
    return Response(
        content="[" + ",".join(m.model_dump_json() for m in payload) + "]",
        media_type="application/json",
        headers={"ETag": etag, "Cache-Control": "private, no-cache"},
    )


def _public_message_read(message: Message) -> MessageRead:
    """Exclude server-only model replay state from conversation responses."""

    metadata = message.metadata_json
    public_metadata = (
        {key: value for key, value in metadata.items() if key not in INTERNAL_MESSAGE_METADATA_KEYS}
        if isinstance(metadata, dict)
        else None
    )
    if public_metadata:
        public_metadata = _with_bounded_research_events(public_metadata)
    return MessageRead(
        id=message.id,
        conversation_id=message.conversation_id,
        role=message.role,
        content=message.content,
        metadata_json=public_metadata or None,
        created_at=message.created_at,
    )


def _with_bounded_research_events(public_metadata: dict) -> dict:
    """Bound persisted tool results to the operator-facing projection.

    ``bound_ui_tool_result`` caps tool results at WRITE time, but rows
    persisted before that carry unbounded results: a single
    ``tool_result.result`` payload can be several megabytes and make up
    nearly all of this endpoint's bytes.
    Bounding at read time gives legacy rows the same preview-with-
    "showing X of Y" projection every new row already has; results that
    are already within the caps pass through byte-identical.

    Copy-on-write throughout: the input dict may alias the ORM row's
    ``metadata_json``, and mutating it would mark the row dirty and write
    the bounded projection back over the stored data — the exact
    truncate-the-source failure this codebase treats as sacred. The
    original is never modified; ``bound_ui_tool_result`` rebuilds every dict
    result (fresh-but-equal when nothing shrank), so changed events are
    detected by equality, not identity.
    """
    events = public_metadata.get("research_events")
    if not isinstance(events, list):
        return public_metadata
    bounded_events: list[Any] = []
    changed = False
    for event in events:
        if isinstance(event, dict) and event.get("type") == "tool_result" and "result" in event:
            bounded_result = bound_ui_tool_result(event["result"])
            if bounded_result != event["result"]:
                event = {**event, "result": bounded_result}
                changed = True
        bounded_events.append(event)
    if not changed:
        return public_metadata
    return {**public_metadata, "research_events": bounded_events}


@router.delete("/conversations/{conversation_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_conversation(
    conversation_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> None:
    from backend.models.workspaces.snapshots import WorkspaceSnapshot

    actor_id = parse_actor(user)
    with get_session() as session:
        conv = session.get(Conversation, conversation_id)
        if conv is None or conv.user_id != actor_id:
            raise HTTPException(status_code=404, detail="Conversation not found")
        verify_project_access(session, conv.project_id, user, capability="agent.use")

        # Delete in FK-dependency order. ``workspace_snapshots`` references
        # ``conversations(id)`` without ``ON DELETE CASCADE``; missing this
        # cleanup was the 500 on every DELETE conversation call — the
        # FK violation bubbled up as an opaque server error because the
        # surrounding transaction rolled back before anything could log.
        stmt_snap = delete(WorkspaceSnapshot).where(
            col(WorkspaceSnapshot.conversation_id) == conversation_id
        )
        stmt_msg = delete(Message).where(col(Message.conversation_id) == conversation_id)
        session.exec(stmt_snap)  # type: ignore[call-overload]
        session.exec(stmt_msg)  # type: ignore[call-overload]
        session.delete(conv)
        session.commit()


@router.post(
    "/conversations/{conversation_id}/messages/{message_id}/truncate",
    status_code=status.HTTP_204_NO_CONTENT,
)
def truncate_after_message(
    conversation_id: uuid.UUID,
    message_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> None:
    """Delete the anchor message and every message created after it.

    Powers explicit message replay and Edit in the chat UI. The client
    selects the row to replace; the next /stream call appends a fresh
    response. Error-card retries use checkpoint resume without truncation.

    The filter pairs ``created_at > anchor.created_at`` with an
    explicit id-equals on the anchor itself -- using ``>=`` alone can
    sweep sibling rows saved in the same millisecond (tool-result
    bursts inside a single turn share a timestamp).
    """
    from sqlalchemy import or_

    with get_session() as session:
        anchor = _load_message_for_owner(session, conversation_id, message_id, user)
        session.exec(  # type: ignore[call-overload]
            delete(Message).where(
                col(Message.conversation_id) == conversation_id,
                or_(
                    col(Message.created_at) > anchor.created_at,
                    col(Message.id) == anchor.id,
                ),
            )
        )
        session.commit()
