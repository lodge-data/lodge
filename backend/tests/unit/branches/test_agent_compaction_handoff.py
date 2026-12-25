from backend.core.agent.compact import (
    COMPACT_SUMMARY_PROMPT,
    SUMMARY_PREFIX,
    _retained_user_messages,
    _truncate_middle_to_token_budget,
)


def test_compaction_prompt_preserves_progress_without_shadow_state() -> None:
    assert "Current progress" in COMPACT_SUMMARY_PROMPT
    assert "clear next steps" in COMPACT_SUMMARY_PROMPT
    assert "Important context, constraints, or user preferences" in COMPACT_SUMMARY_PROMPT
    assert "another LLM that will resume the task" in COMPACT_SUMMARY_PROMPT
    assert SUMMARY_PREFIX.startswith("Another language model started")
    assert "work_state" not in COMPACT_SUMMARY_PROMPT
    assert "cursor" not in COMPACT_SUMMARY_PROMPT


def test_compaction_retains_real_user_intent_not_tool_chatter() -> None:
    messages = [
        {"role": "user", "content": "Build the complete roster ontology."},
        {"role": "assistant", "content": "I will inspect it."},
        {"role": "tool", "content": "large transient output"},
        {"role": "user", "content": f"{SUMMARY_PREFIX}\nstale summary"},
        {"role": "user", "content": "Continue through every team."},
    ]

    assert _retained_user_messages(messages) == [messages[0], messages[-1]]


def test_retained_oversized_user_message_keeps_both_ends_like_codex() -> None:
    content = "start-" + ("x" * 100) + "-end"

    truncated = _truncate_middle_to_token_budget(content, 8)

    assert truncated.startswith("start-")
    assert truncated.endswith("-end")
    assert "tokens truncated" in truncated
