"""The production signal scan reads the real messages table correctly."""

from __future__ import annotations

import runpy
from datetime import timedelta
from pathlib import Path

import pytest
from sqlmodel import Session

from backend.models.base import utcnow
from backend.models.communications.conversations import Conversation, Message
from backend.models.projects.projects import Project

pytestmark = pytest.mark.integration

REPO_ROOT = Path(__file__).resolve().parents[5]
SCAN = runpy.run_path(str(REPO_ROOT / "scripts/platform-guide-signals.py"))

_EVENTS = [
    {"type": "text", "text": "Customer Acme prose"},
    {"type": "tool_start", "tool": "execute_shell", "input": {"code": "ChatPanel.tsx"}},
    {"type": "tool_result", "tool": "query_ontology", "is_error": True, "result": {"error": "x"}},
    {"type": "tool_result", "tool": "query_ontology", "is_error": False, "result": "Acme rows"},
]


def _message(conversation: Conversation, at, role="assistant", metadata=None) -> Message:
    return Message(
        conversation_id=conversation.id,
        role=role,
        content="",
        metadata_json=metadata,
        created_at=at,
    )


def test_scan_pages_finished_assistant_messages_and_keeps_only_tool_signals(
    db_session: Session, project: Project, admin_user
) -> None:
    conversation = Conversation(project_id=project.id, user_id=admin_user.id, title="scan")
    db_session.add(conversation)
    db_session.commit()
    start = utcnow() - timedelta(minutes=10)
    finished = [
        _message(conversation, start + timedelta(seconds=i), metadata={"research_events": _EVENTS})
        for i in range(5)
    ]
    without_events = _message(conversation, start + timedelta(seconds=6))
    db_session.add_all(
        [
            *finished,
            without_events,
            _message(conversation, start + timedelta(seconds=7), role="user"),
            _message(
                conversation,
                start + timedelta(seconds=8),
                metadata={"turn_in_progress": True, "research_events": _EVENTS},
            ),
        ]
    )
    db_session.commit()

    traces = list(SCAN["page_traces"](db_session.connection(), start, utcnow(), page_size=2))

    # Three pages of two, in order, without the user turn or the unfinished one.
    assert [t.message_id for t in traces] == [str(m.id) for m in [*finished, without_events]]
    assert {t.project_id for t in traces} == {str(project.id)}
    # Only tool calls and failed results leave the database; prose and output stay.
    assert all(t.events == [_EVENTS[1], _EVENTS[2]] for t in traces[:5])
    assert traces[-1].events == []
