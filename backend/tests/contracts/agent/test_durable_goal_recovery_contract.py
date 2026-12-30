from __future__ import annotations

import inspect

from backend.api.research.conversation_runtime import (
    load_owned_conversation_across_branches,
)
from backend.api.research.goal_continuation_handoff import enqueue_goal_continuation
from backend.api.research.stream import _stream_research, cancel_run
from backend.core.agent.goal_blocking import audit_blocked_transition
from backend.core.agent.goal_state import (
    claim_due_goal_continuations,
    stop_goal_after_turn_error,
)
from backend.modules.managed_pipelines.agent_task_goal_continuation import (
    continue_active_goal,
)
from backend.workers.agent_goals import (
    _continue_agent_goal,
    _continue_scoped_agent_goal,
    continue_agent_goal,
)


def test_goal_recovery_keeps_canonical_authorization_and_provider_boundaries() -> None:
    source = inspect.getsource(_continue_scoped_agent_goal)

    assert "get_active_agent(session)" in source
    assert "get_preferred_codex_agent" not in source
    assert "tenant_scope(tenant_id)" in source
    call = "response = await _stream_research("
    assert call in source
    assert source.index("tenant_scope(tenant_id)") < source.index(call)
    assert "verify_project_access" not in source


def test_goal_recovery_does_not_call_the_agent_loop_directly() -> None:
    source = inspect.getsource(_continue_scoped_agent_goal)

    assert "AgentLoop" not in source
    assert "provider_override=ResearchProviderOverride(" in source


def test_goal_recovery_uses_the_process_owned_durable_event_loop() -> None:
    source = inspect.getsource(continue_agent_goal.fn)

    assert "run_durable_coroutine(" in source
    assert ".run_until_complete(" not in source


def test_goal_recovery_reenters_the_persisted_project_branch() -> None:
    source = inspect.getsource(_continue_agent_goal)

    assert "include_all_project_branches=True" in source
    assert "selected_branch_scope(project_branch_id)" in source
    assert "await _continue_scoped_agent_goal" in source


def test_chat_recovery_excludes_managed_pipeline_transcripts() -> None:
    source = inspect.getsource(claim_due_goal_continuations)

    assert "Conversation.visible_in_chat_list" in source
    assert '"completion_pending"' in source
    assert "include_all_project_branches=True" in source
    assert "selected_branch_scope(project_branch_id)" in source


def test_explicit_blocked_goal_is_host_gated_for_three_turns() -> None:
    source = inspect.getsource(audit_blocked_transition)

    assert "BLOCKED_TURN_THRESHOLD" in source
    assert "turn_number == previous_turn + 1" in source
    assert 'goal.status = "blocked"' in source
    assert "continuation_not_before = None" in source


def test_goal_continuation_happens_after_turn_release_not_inside_agent_loop() -> None:
    handoff_source = inspect.getsource(enqueue_goal_continuation)
    stream_source = inspect.getsource(_stream_research)

    assert "record_goal_continuation_turn" in handoff_source
    assert 'goal.get("status") != "active"' in handoff_source
    assert "continue_active_goal_after_release" in stream_source
    assert "on_released=continue_active_goal_after_release" in stream_source
    assert "if cancel_event.is_set():" in stream_source
    assert "if not checkpointed.is_set() or cancel_event.is_set():" not in stream_source


def test_terminal_turn_errors_stop_goals_before_outer_continuation() -> None:
    stream_source = inspect.getsource(_stream_research)
    stop_source = inspect.getsource(stop_goal_after_turn_error)

    assert 'if event.type == "error":' in stream_source
    assert "stop_goal_after_turn_error" in stream_source
    assert stream_source.index("stop_goal_after_turn_error") < stream_source.index(
        "continue_active_goal_after_release"
    )
    assert '{"blocked", "usage_limited"}' in stop_source
    assert 'ConversationAgentGoal.status).in_(("active", "completion_pending"))' in stop_source


def test_managed_pipeline_continuations_advance_durable_goal_turns() -> None:
    source = inspect.getsource(continue_active_goal)

    assert "record_goal_continuation_turn(" in source
    assert source.index("record_goal_continuation_turn(") < source.index(
        "continuation_result = _run_agent_loop("
    )


def test_operator_stop_follows_the_conversation_across_project_branches() -> None:
    source = inspect.getsource(cancel_run)
    lookup_source = inspect.getsource(load_owned_conversation_across_branches)

    assert "load_owned_conversation_across_branches" in source
    assert "project_branch_id = conversation.project_branch_id" in source
    assert "selected_branch_scope(project_branch_id)" in source
    assert "await run_manager.cancel(conversation_id)" in source
    assert source.index("pause_active_goal(") < source.index(
        "await run_manager.cancel(conversation_id)"
    )
    assert "Conversation.user_id == actor_id" in lookup_source
    assert "include_all_project_branches=True" in lookup_source
    assert "verify_project_access" in lookup_source
