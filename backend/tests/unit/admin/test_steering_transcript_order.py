"""A steering interjection reloads below the turn it was aimed at.

Transcripts order by ``created_at``. Steering messages are persisted the
instant they are sent, while the assistant row is written mid-turn by the
checkpoint. Stamping that row when it happened to be first written put a steer
sent in the first ten seconds above the assistant turn and one sent later
below it, on nothing but where the checkpoint boundary fell.
"""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session, col, select

import backend.api.research.router as research_api
from backend.api.research.message_helpers import (
    _checkpoint_assistant_turn,
    _finalize_assistant_turn,
)
from backend.models.access.users import User
from backend.models.base import utcnow
from backend.models.communications.conversations import Conversation, Message
from backend.models.projects.projects import Project

pytestmark = pytest.mark.integration


def _conversation(db_session: Session, project: Project, user: User) -> Conversation:
    conversation = Conversation(
        id=uuid.uuid4(),
        project_id=project.id,
        user_id=user.id,
        title="Steering order",
    )
    db_session.add(conversation)
    db_session.commit()
    return conversation


def _transcript(db_session: Session, conversation_id: uuid.UUID) -> list[str]:
    rows = db_session.exec(
        select(Message)
        .where(Message.conversation_id == conversation_id)
        .order_by(col(Message.created_at).asc())
    ).all()
    return [f"{row.role}:{row.content}" for row in rows]


def test_steer_sent_before_the_first_checkpoint_still_reloads_below_the_turn(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(research_api, "_session_factory", session_factory)
    conversation = _conversation(db_session, project, admin_user)

    # The stream persists the question, then starts the turn: `turn_started_at`
    # is captured after the user row exists, which is what keeps the question
    # above the answer.
    db_session.add(
        Message(conversation_id=conversation.id, role="user", content="question")
    )
    db_session.commit()
    turn_started_at = utcnow()

    # The operator steers immediately -- before the turn has been checkpointed
    # even once, so the assistant row does not exist yet.
    db_session.add(
        Message(
            conversation_id=conversation.id,
            role="user",
            content="steer",
            metadata_json={"steering": True},
        )
    )
    db_session.commit()

    _checkpoint_assistant_turn(
        conversation.id, None, "partial answer", [], turn_started_at
    )

    assert _transcript(db_session, conversation.id) == [
        "user:question",
        "assistant:partial answer",
        "user:steer",
    ]


def test_a_turn_that_finishes_before_any_checkpoint_orders_the_same_way(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The finalize path creates the row itself when the turn was too short to
    be checkpointed, and must stamp it the same way."""
    monkeypatch.setattr(research_api, "_session_factory", session_factory)
    conversation = _conversation(db_session, project, admin_user)

    db_session.add(
        Message(conversation_id=conversation.id, role="user", content="question")
    )
    db_session.commit()
    turn_started_at = utcnow()
    db_session.add(
        Message(
            conversation_id=conversation.id,
            role="user",
            content="steer",
            metadata_json={"steering": True},
        )
    )
    db_session.commit()

    _finalize_assistant_turn(
        conversation.id, None, "answer", started_at=turn_started_at
    )

    assert _transcript(db_session, conversation.id) == [
        "user:question",
        "assistant:answer",
        "user:steer",
    ]


def test_successive_steers_keep_the_order_they_were_sent(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(research_api, "_session_factory", session_factory)
    conversation = _conversation(db_session, project, admin_user)

    db_session.add(
        Message(conversation_id=conversation.id, role="user", content="question")
    )
    db_session.commit()
    turn_started_at = utcnow()

    message_id = _checkpoint_assistant_turn(
        conversation.id, None, "partial", [], turn_started_at
    )
    for text in ("steer one", "steer two"):
        db_session.add(
            Message(
                conversation_id=conversation.id,
                role="user",
                content=text,
                metadata_json={"steering": True},
            )
        )
        db_session.commit()

    # A later checkpoint updates the row in place; it must not re-stamp it and
    # jump the finished turn back below the steers.
    _checkpoint_assistant_turn(
        conversation.id, message_id, "more", [], turn_started_at
    )
    _finalize_assistant_turn(
        conversation.id, message_id, "final answer", started_at=turn_started_at
    )

    assert _transcript(db_session, conversation.id) == [
        "user:question",
        "assistant:final answer",
        "user:steer one",
        "user:steer two",
    ]
