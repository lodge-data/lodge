from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

import backend.api.research.router as research_api
from backend.api.research.message_helpers import _load_full_messages_and_model_state
from backend.api.research.stream import _replace_last_assistant_content
from backend.models.access.users import User
from backend.models.communications.conversations import Conversation, Message
from backend.models.projects.projects import Project

pytestmark = pytest.mark.integration


def test_replace_last_assistant_content_updates_empty_final_message() -> None:
    messages = [
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": "call_1",
                    "type": "function",
                    "function": {"name": "query_workflow_automation", "arguments": "{}"},
                }
            ],
        },
        {"role": "tool", "tool_call_id": "call_1", "content": "{}"},
        {"role": "assistant", "content": ""},
    ]

    _replace_last_assistant_content(messages, "Workflow fixed.")

    assert messages[-1] == {"role": "assistant", "content": "Workflow fixed."}


def test_replace_last_assistant_content_appends_after_tool_call_history() -> None:
    messages = [
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": "call_1",
                    "type": "function",
                    "function": {"name": "control_workflow_automation", "arguments": "{}"},
                }
            ],
        },
        {"role": "tool", "tool_call_id": "call_1", "content": "{}"},
    ]

    _replace_last_assistant_content(messages, "Workflow fixed.")

    assert messages[-1] == {"role": "assistant", "content": "Workflow fixed."}
    assert messages[0]["tool_calls"][0]["id"] == "call_1"


def test_save_turn_messages_persists_full_tool_history(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    conversation = Conversation(
        id=uuid.uuid4(),
        project_id=project.id,
        user_id=admin_user.id,
        title="Transform troubleshooting",
    )
    db_session.add(conversation)
    db_session.flush()

    assistant = Message(
        conversation_id=conversation.id,
        role="assistant",
        content="I edited the transform.",
        metadata_json={"research_events": [{"type": "tool_result"}]},
    )
    db_session.add(assistant)
    db_session.commit()

    full_messages = [
        {"role": "system", "content": "system prompt"},
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": "call_1",
                    "type": "function",
                    "function": {
                        "name": "control_transform_workspace",
                        "arguments": '{"action":"read"}',
                    },
                }
            ],
        },
        {
            "role": "tool",
            "tool_call_id": "call_1",
            "content": '{"cells":[]}',
        },
    ]

    monkeypatch.setattr(research_api, "_session_factory", session_factory)

    model_session_state = {
        "version": 1,
        "provider": "openai",
        "model": "gpt-test",
        "canonical_items": [{"type": "compaction", "encrypted_content": "opaque"}],
    }
    research_api._save_turn_messages(
        conversation.id,
        full_messages,
        model_session_state,
    )

    db_session.expire_all()
    saved = db_session.get(Message, assistant.id)
    assert saved is not None
    assert saved.metadata_json is not None
    assert saved.metadata_json["research_events"] == [{"type": "tool_result"}]
    assert saved.metadata_json["full_messages"][1]["tool_calls"][0]["id"] == "call_1"
    assert saved.metadata_json["model_session_state"] == model_session_state

    reloaded = research_api._load_full_messages(conversation.id)
    assert [msg["role"] for msg in reloaded] == ["assistant", "tool"]
    assert reloaded[0]["tool_calls"][0]["function"]["name"] == "control_transform_workspace"
    _, reloaded_model_state = _load_full_messages_and_model_state(conversation.id)
    assert reloaded_model_state == model_session_state


def test_replay_strips_legacy_workspace_context_from_operator_turns(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    conversation = Conversation(
        project_id=project.id,
        user_id=admin_user.id,
        title="Avatar follow-up",
    )
    db_session.add(conversation)
    db_session.flush()
    db_session.add(
        Message(
            conversation_id=conversation.id,
            role="assistant",
            content="Prior answer",
            metadata_json={
                "full_messages": [
                    {
                        "role": "user",
                        "content": (
                            "which avatars did you recently add?\n\n"
                            "[Workspace context]\n"
                            "type: app\nworkspace_id: app-123\n"
                            "[/Workspace context]"
                        ),
                    },
                    {"role": "assistant", "content": "Prior answer"},
                ]
            },
        )
    )
    db_session.commit()
    monkeypatch.setattr(research_api, "_session_factory", session_factory)

    replay, _ = _load_full_messages_and_model_state(conversation.id)

    assert replay[0] == {
        "role": "user",
        "content": "which avatars did you recently add?",
    }


def test_fallback_replay_strips_legacy_workspace_context(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    conversation = Conversation(
        project_id=project.id,
        user_id=admin_user.id,
        title="Roster follow-up",
    )
    db_session.add(conversation)
    db_session.flush()
    db_session.add(
        Message(
            conversation_id=conversation.id,
            role="user",
            content=(
                "find every official roster source\n\n"
                "[Workspace context]\ntype: workflow_automation\n[/Workspace context]"
            ),
        )
    )
    db_session.commit()
    monkeypatch.setattr(research_api, "_session_factory", session_factory)

    replay, _ = _load_full_messages_and_model_state(conversation.id)

    assert replay == [{"role": "user", "content": "find every official roster source"}]


def test_save_turn_messages_does_not_replace_history_with_empty_array(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    conversation = Conversation(
        id=uuid.uuid4(),
        project_id=project.id,
        user_id=admin_user.id,
        title="Provider error replay",
    )
    db_session.add(conversation)
    db_session.flush()

    assistant = Message(
        conversation_id=conversation.id,
        role="assistant",
        content="Tool ran.",
        metadata_json={
            "full_messages": [
                {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {
                            "id": "call_1",
                            "type": "function",
                            "function": {
                                "name": "control_workflow_automation",
                                "arguments": '{"action":"start_test_run"}',
                            },
                            "extra_content": {"google": {"thought_signature": "signature-a"}},
                        }
                    ],
                },
                {"role": "tool", "tool_call_id": "call_1", "content": "{}"},
            ]
        },
    )
    db_session.add(assistant)
    db_session.commit()

    monkeypatch.setattr(research_api, "_session_factory", session_factory)

    research_api._save_turn_messages(conversation.id, [])

    db_session.expire_all()
    saved = db_session.get(Message, assistant.id)
    assert saved is not None
    full_messages = (saved.metadata_json or {}).get("full_messages")
    assert full_messages[0]["tool_calls"][0]["extra_content"] == {
        "google": {"thought_signature": "signature-a"}
    }


def test_save_turn_messages_preserves_canonical_context_across_resume(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A checkpoint must reload the exact structured tool evidence it saved."""

    conversation = Conversation(
        id=uuid.uuid4(),
        project_id=project.id,
        user_id=admin_user.id,
        title="Big context",
    )
    db_session.add(conversation)
    db_session.flush()
    assistant = Message(
        conversation_id=conversation.id,
        role="assistant",
        content="done",
        metadata_json={},
    )
    db_session.add(assistant)
    db_session.commit()

    big_content = "x" * 150_000
    full_messages = [
        {"role": "system", "content": "system prompt"},
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": "call_1",
                    "type": "function",
                    "function": {"name": "control_transform_workspace", "arguments": "{}"},
                }
            ],
        },
        {"role": "tool", "tool_call_id": "call_1", "content": big_content},
    ]
    monkeypatch.setattr(research_api, "_session_factory", session_factory)

    research_api._save_turn_messages(conversation.id, full_messages)

    assert full_messages[2]["content"] == big_content
    db_session.expire_all()
    saved = db_session.get(Message, assistant.id)
    assert saved is not None
    persisted = saved.metadata_json["full_messages"]
    tool_msg = next(m for m in persisted if m.get("role") == "tool")
    assert tool_msg["content"] == big_content

    reloaded = research_api._load_full_messages(conversation.id)
    reloaded_tool = next(m for m in reloaded if m.get("role") == "tool")
    assert reloaded_tool["content"] == big_content


def test_load_full_messages_replaces_old_goal_context_instead_of_accumulating_it(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    conversation = Conversation(
        id=uuid.uuid4(),
        project_id=project.id,
        user_id=admin_user.id,
        title="Durable continuation",
    )
    db_session.add(conversation)
    db_session.flush()
    assistant = Message(
        conversation_id=conversation.id,
        role="assistant",
        content="checkpoint",
        metadata_json={
            "full_messages": [
                {
                    "role": "user",
                    "content": (
                        '<lodge_internal_context source="goal">'
                        "old snapshot</lodge_internal_context>"
                    ),
                },
                {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {
                            "id": "call_1",
                            "type": "function",
                            "function": {"name": "query_project_sql", "arguments": "{}"},
                        }
                    ],
                },
                {"role": "tool", "tool_call_id": "call_1", "content": "64 rows"},
            ]
        },
    )
    db_session.add(assistant)
    db_session.commit()
    monkeypatch.setattr(research_api, "_session_factory", session_factory)

    reloaded = research_api._load_full_messages(conversation.id)

    assert [message["role"] for message in reloaded] == ["assistant", "tool"]
    assert reloaded[-1]["content"] == "64 rows"


class _OverviewStub:
    def __init__(self) -> None:
        self.calls = 0

    def name(self) -> str:
        return "get_project_overview"

    async def execute(self, tool_input: dict) -> dict:
        self.calls += 1
        return {
            "project": {"name": f"Read {self.calls}", "description": ""},
            "branch": {"id": None, "name": "Main"},
            "asset_counts": {"Entities": self.calls},
        }


@pytest.mark.asyncio
async def test_project_context_is_pinned_per_conversation_and_branch(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.api.research.message_helpers import _save_turn_messages, turn_project_context

    conversation = Conversation(project_id=project.id, user_id=admin_user.id, title="Pinned")
    db_session.add(conversation)
    db_session.flush()
    db_session.add(Message(conversation_id=conversation.id, role="assistant", content="Done."))
    db_session.commit()
    monkeypatch.setattr(research_api, "_session_factory", session_factory)
    tool = _OverviewStub()
    history = [{"role": "system", "content": "prompt"}, {"role": "user", "content": "hi"}]

    first = await turn_project_context(conversation.id, [tool], "main")
    _save_turn_messages(conversation.id, history, None, first)
    second = await turn_project_context(conversation.id, [tool], "main")
    other_branch = await turn_project_context(conversation.id, [tool], str(uuid.uuid4()))

    assert first is not None and "Read 1" in first["text"]
    # A later turn on the same branch reuses the exact text, so the system
    # prompt, and with it the provider cache and response chain, is unchanged.
    assert second == first
    assert tool.calls == 2
    assert other_branch is not None and "Read 2" in other_branch["text"]


def test_a_killed_turn_hands_its_steps_to_the_next_one(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.api.research.message_helpers import _checkpoint_assistant_turn, _save_message

    conversation = Conversation(
        id=uuid.uuid4(), project_id=project.id, user_id=admin_user.id, title="Killed"
    )
    db_session.add(conversation)
    db_session.commit()
    monkeypatch.setattr(research_api, "_session_factory", session_factory)

    old = [{"role": "user", "content": "Load it"}, {"role": "assistant", "content": "Loaded."}]
    _save_message(conversation.id, "user", "Load it")
    _save_message(conversation.id, "assistant", "Loaded.", {"full_messages": old})
    _save_message(conversation.id, "user", "Now tidy the tables")
    _checkpoint_assistant_turn(
        conversation.id,
        None,
        "",
        [
            {"type": "text", "text": "Looking first."},
            {"type": "tool_start", "tool": "a", "input": {"n": 1}, "tool_call_id": "c1"},
            {"type": "tool_start", "tool": "b", "input": {}, "tool_call_id": "c2"},
            {"type": "tool_result", "tool": "a", "tool_call_id": "c1", "result": {"rows": 7}},
        ],
    )

    messages, _state = _load_full_messages_and_model_state(conversation.id)

    assert [m["role"] for m in messages] == [
        "user",
        "assistant",
        "user",
        "assistant",
        "assistant",
        "tool",
        "assistant",
        "tool",
    ]
    assert messages[4]["tool_calls"][0]["function"] == {"name": "a", "arguments": '{"n": 1}'}
    assert '"rows": 7' in messages[5]["content"]
    assert "Lodge restarted before this step finished" in messages[7]["content"]
