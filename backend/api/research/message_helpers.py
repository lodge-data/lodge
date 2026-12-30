"""Message persistence helpers for research stream and retry routes."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Callable, Iterable
from datetime import datetime
from typing import TYPE_CHECKING, Any, cast

from fastapi import HTTPException
from sqlalchemy import JSON, literal
from sqlalchemy.orm.attributes import flag_modified
from sqlmodel import col, select

from backend.api.deps import get_session, parse_actor, verify_project_access
from backend.core.agent.loop.vision import MAX_VISION_IMAGES, drop_older_images
from backend.core.auth.base import AuthUser
from backend.models.communications.conversations import Conversation, Message

if TYPE_CHECKING:
    from backend.core.agent.contracts import Tool

_TURN_ABORTED_CONTENT = (
    "<turn_aborted>\n"
    "The previous turn was interrupted on purpose. Any running unified exec processes may "
    "still be running in the background. If any tools/commands were aborted, they may have "
    "partially executed.\n"
    "</turn_aborted>"
)


def _interrupted_turn_history(
    replay_messages: list[dict],
    live_messages: list[dict],
) -> list[dict]:
    """Append Codex's abort marker without replacing established history.

    A task can be cancelled before ``AgentLoop.run`` publishes its live list.
    In that race the durable replay loaded for the turn is authoritative; a
    tiny task-local fragment must never replace it.
    """
    history = list(live_messages)
    if not history or (replay_messages and replay_messages[-1] not in history):
        history = list(replay_messages)
    marker = {"role": "user", "content": _TURN_ABORTED_CONTENT}
    if not history or history[-1] != marker:
        history.append(marker)
    return history


def _research_session_factory() -> Callable[[], Any]:
    import backend.api.research.router as research_api

    factory = getattr(research_api, "_session_factory", None)
    if factory is None:
        raise RuntimeError("Research agent not initialized")
    return cast(Callable[[], Any], factory)


def _load_message_for_owner(
    session, conversation_id: uuid.UUID, message_id: uuid.UUID, user: AuthUser
) -> Message:
    """Ownership + lineage guard shared by edit and truncate."""
    actor_id = parse_actor(user)
    conv = session.get(Conversation, conversation_id)
    if conv is None or conv.user_id != actor_id:
        raise HTTPException(status_code=404, detail="Conversation not found")
    verify_project_access(session, conv.project_id, user, capability="agent.use")

    msg = session.get(Message, message_id)
    if msg is None or msg.conversation_id != conversation_id:
        raise HTTPException(status_code=404, detail="Message not found")
    return msg


def _load_full_messages(conversation_id: uuid.UUID) -> list[dict]:
    return _load_full_messages_and_model_state(conversation_id)[0]


def _load_full_messages_and_model_state(
    conversation_id: uuid.UUID,
) -> tuple[list[dict], dict[str, Any] | None]:
    """Load the full OpenAI-format message history for a conversation.

    Checks for a stored full_messages array in the last assistant message's
    metadata. The provider-native compacted state comes from that same row so a
    resumed turn does not add another database round trip.
    """
    from backend.core.agent.loop.messages import close_unanswered_tool_calls
    from backend.core.agent.prompt_sanitize import sanitize_replay_message

    with _research_session_factory()() as session:
        msgs = session.exec(
            select(Message)
            .where(Message.conversation_id == conversation_id)
            .order_by(col(Message.created_at).asc())
        ).all()

        # Check if the last assistant message has full_messages stored
        for msg in reversed(msgs):
            if msg.role == "assistant" and msg.metadata_json:
                state = msg.metadata_json.get("model_session_state")
                model_session_state = dict(state) if isinstance(state, dict) else None
                full_msgs = msg.metadata_json.get("full_messages")
                if full_msgs and isinstance(full_msgs, list):
                    # Strip the system message (will be re-added by the loop)
                    result = [
                        sanitize_replay_message(m)
                        for m in full_msgs
                        if m.get("role") != "system" and not _is_replaceable_runtime_context(m)
                    ]
                    # A run stopped mid tool-batch stores tool calls whose
                    # results never arrived. Providers reject that history
                    # outright, so close the gaps before it is ever sent --
                    # here rather than at write time, so conversations
                    # already holding a torn history recover on next load.
                    result = close_unanswered_tool_calls(result)
                    # A prompt can be saved before a run reaches its first
                    # checkpoint. Keep those newer turns instead of resuming
                    # the preceding task. Steering already captured by this
                    # snapshot must not be appended a second time.
                    for later in msgs:
                        if later.created_at <= msg.created_at:
                            continue
                        if _was_cut_off(later):
                            result.extend(_history_of(later))
                            continue
                        if later.role != "user":
                            continue
                        if (later.metadata_json or {}).get("steering") and (
                            later.created_at <= msg.updated_at
                        ):
                            continue
                        result.extend(_fallback_messages([later]))
                    return result, model_session_state

        # Fallback: simple role+content. Skip system messages — they're
        # UI-level markers (e.g. mode-switch provenance) and re-injecting
        # them would leak a second system prompt into the agent loop.
        history: list[dict] = []
        for msg in msgs:
            history.extend(_history_of(msg) if _was_cut_off(msg) else _fallback_messages([msg]))
        return history, None


def _was_cut_off(msg: Message) -> bool:
    """Whether the process running this turn died before it could finish it."""
    return msg.role == "assistant" and bool((msg.metadata_json or {}).get(TURN_IN_PROGRESS_KEY))


def _history_of(msg: Message) -> list[dict]:
    from backend.api.research.cut_off_turn import saved_steps
    from backend.core.agent.prompt_sanitize import sanitize_replay_message

    events = (msg.metadata_json or {}).get("research_events") or []
    return [sanitize_replay_message(item) for item in saved_steps(events)]


def _fallback_messages(msgs: list[Message]) -> list[dict]:
    # Skip system messages: they are UI-level markers and the loop injects its
    # own authoritative system prompt.
    from backend.core.agent.prompt_sanitize import sanitize_replay_message

    return [
        sanitize_replay_message({"role": msg.role, "content": msg.content})
        for msg in msgs
        if msg.role != "system"
    ]


def _is_replaceable_runtime_context(message: dict) -> bool:
    """Whether a persisted prompt fragment is regenerated from host state.

    Goal context is injected at the start of every run. Keeping older copies in
    replay history created one extra synthetic user turn per checkpoint and
    repeatedly instructed the model to restart discovery. The current goal row
    is authoritative and is reinjected by ``AgentLoop``.
    """
    if message.get("role") != "user":
        return False
    content = message.get("content")
    return isinstance(content, str) and content.startswith(
        (
            '<lodge_internal_context source="goal">',
            '<lodge_internal_context source="goal_completion_audit">',
        )
    )


def _save_message(
    conversation_id: uuid.UUID,
    role: str,
    content: str,
    metadata: dict | None = None,
) -> uuid.UUID:
    """Persist a message and return its DB id.

    Returning the id lets the streaming endpoint emit ``user_message``
    and ``assistant_message`` SSE events so the client can replace the
    UUIDs it optimistically assigned with authoritative ones -- Retry
    and Edit in the chat UI key off the DB id.
    """
    with _research_session_factory()() as session:
        msg = Message(
            conversation_id=conversation_id,
            role=role,
            content=content,
            metadata_json=metadata,
        )
        session.add(msg)
        session.commit()
        session.refresh(msg)
        return msg.id


#: Metadata flag on an assistant message whose turn has not finished. Set by
#: every checkpoint, cleared by the final save. A row still carrying it after
#: its run has died is the crash-recovered transcript of an interrupted turn.
TURN_IN_PROGRESS_KEY = "turn_in_progress"


def _checkpoint_assistant_turn(
    conversation_id: uuid.UUID,
    message_id: uuid.UUID | None,
    content: str,
    research_events: list[dict],
    started_at: datetime | None = None,
) -> uuid.UUID:
    """Persist the turn-so-far, creating the assistant row on first call.

    The assistant message used to be written once, when the turn ended. The
    whole transcript lived in process memory until then, so a deploy, a
    dev-server reload, or a crash erased an hour of streamed work as if it
    had never happened -- the operator had watched it, and the database had
    never heard of it. Checkpointing bounds the loss to the interval since
    the last call.

    ``started_at`` stamps the row with the moment the turn began rather than
    the moment it was first checkpointed. Transcripts order by ``created_at``,
    and steering interjections are persisted the instant they are sent -- so
    without this, a steer sent before the first checkpoint sorted above the
    assistant turn and one sent after sorted below, purely on where the
    10-second boundary happened to fall.

    ``research_events`` is stored as-is; the expensive postprocessing
    (citation extraction, page-preview bounding) still happens only at the
    final save, which overwrites this row in place.
    """

    with _research_session_factory()() as session:
        msg = session.get(Message, message_id) if message_id is not None else None
        if msg is None or msg.conversation_id != conversation_id:
            msg = Message(
                conversation_id=conversation_id,
                role="assistant",
                content=content,
                metadata_json={
                    "research_events": research_events,
                    TURN_IN_PROGRESS_KEY: True,
                },
            )
            if started_at is not None:
                msg.created_at = started_at
            session.add(msg)
            session.commit()
            session.refresh(msg)
            return msg.id
        msg.content = content
        msg.metadata_json = {
            **(msg.metadata_json or {}),
            "research_events": research_events,
            TURN_IN_PROGRESS_KEY: True,
        }
        flag_modified(msg, "metadata_json")
        session.add(msg)
        session.commit()
        return msg.id


def _finalize_assistant_turn(
    conversation_id: uuid.UUID,
    message_id: uuid.UUID | None,
    content: str,
    metadata: dict | None = None,
    started_at: datetime | None = None,
) -> uuid.UUID:
    """Write the finished turn, replacing any checkpoint of it.

    Falls back to creating the row when no checkpoint ever ran (a turn can
    finish before the first checkpoint interval elapses), which makes this a
    drop-in replacement for the old end-of-turn ``_save_message`` call. That
    fallback takes ``started_at`` for the same reason the checkpoint does: a
    short turn that was steered must still sort ahead of the steer.
    """

    with _research_session_factory()() as session:
        msg = session.get(Message, message_id) if message_id is not None else None
        if msg is None or msg.conversation_id != conversation_id:
            msg = Message(
                conversation_id=conversation_id,
                role="assistant",
                content=content,
                metadata_json=metadata,
            )
            if started_at is not None:
                msg.created_at = started_at
            session.add(msg)
            session.commit()
            session.refresh(msg)
            return msg.id
        msg.content = content
        merged = {**(msg.metadata_json or {}), **(metadata or {})}
        merged.pop(TURN_IN_PROGRESS_KEY, None)
        msg.metadata_json = merged
        flag_modified(msg, "metadata_json")
        session.add(msg)
        session.commit()
        return msg.id


def _maybe_update_title(
    conversation_id: uuid.UUID,
    question: str,
    response: str,
) -> None:
    """Generate a short title for the conversation from the first exchange."""
    with get_session() as session:
        conv = session.get(Conversation, conversation_id)
        if conv is None:
            return
        if conv.title and conv.title != question[:100]:
            return
        title = question.strip().split("\n")[0][:60]
        if len(question) > 60:
            title = title.rsplit(" ", 1)[0] + "..."
        conv.title = title
        session.add(conv)
        session.commit()


# The project context block rendered into this conversation's system prompt,
# as {"branch": <branch id or "main">, "text": <block>}. It holds only what
# the owner's own turn read through their authorized overview tool.
PROJECT_CONTEXT_METADATA_KEY = "project_context"


def _latest_project_context_pin(conversation_id: uuid.UUID) -> dict | None:
    # Select the one key: the same metadata holds the full replay transcript.
    # ``->`` reads it from the stored json without casting the whole value.
    pin_value = col(Message.metadata_json).op("->", return_type=JSON)(
        literal(PROJECT_CONTEXT_METADATA_KEY)
    )
    with _research_session_factory()() as session:
        pin = session.exec(
            select(pin_value)
            .where(
                Message.conversation_id == conversation_id,
                Message.role == "assistant",
                pin_value.is_not(None),
            )
            .order_by(col(Message.created_at).desc())
            .limit(1)
        ).first()
    return pin if isinstance(pin, dict) else None


async def turn_project_context(
    conversation_id: uuid.UUID, tools: Iterable[Tool], branch: str
) -> dict[str, str] | None:
    """The project context pin for this turn's system prompt.

    The system prompt must stay identical across a conversation's turns: the
    provider prompt cache matches by prefix and the native Responses chain
    resumes only under the same instructions. So the block is read once per
    conversation and branch, and later turns reuse that text, which says it
    is a snapshot. A turn on another branch reads a fresh block.
    """

    from backend.core.agent.project_context import load_project_context

    pin = await asyncio.to_thread(_latest_project_context_pin, conversation_id)
    if pin is not None and pin.get("branch") == branch and isinstance(pin.get("text"), str):
        return {"branch": branch, "text": pin["text"]}
    text = await load_project_context(tools)
    return {"branch": branch, "text": text} if text else None


def _save_turn_messages(
    conversation_id: uuid.UUID,
    full_messages: list[dict],
    model_session_state: dict[str, Any] | None = None,
    project_context: dict[str, str] | None = None,
) -> None:
    """Store the full message array in the last assistant message's metadata."""
    if not full_messages:
        return
    if not any(message.get("role") != "system" for message in full_messages):
        return
    # This is the canonical replay history for a resumed run. Do not apply a
    # second, fixed-size budget here: the loop already bounds individual tool
    # results and compacts against the selected model's real context window.
    # Rewriting the persisted transcript at 100K characters made a checkpoint
    # materially different from the live run that produced it.
    with _research_session_factory()() as session:
        last_assistant = session.exec(
            select(Message)
            .where(
                Message.conversation_id == conversation_id,
                Message.role == "assistant",
            )
            .order_by(col(Message.created_at).desc())
            .limit(1)
        ).first()

        if last_assistant is not None:
            meta = dict(last_assistant.metadata_json or {})
            stored = list(full_messages)
            drop_older_images(stored, keep=MAX_VISION_IMAGES)
            meta["full_messages"] = stored
            if model_session_state is not None:
                meta["model_session_state"] = model_session_state
            else:
                meta.pop("model_session_state", None)
            if project_context is not None:
                meta[PROJECT_CONTEXT_METADATA_KEY] = project_context
            last_assistant.metadata_json = meta
            flag_modified(last_assistant, "metadata_json")
            session.add(last_assistant)
            session.commit()
