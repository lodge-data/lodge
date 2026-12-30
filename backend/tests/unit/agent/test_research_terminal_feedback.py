from backend.api.research.terminal_feedback import (
    CUT_OFF_MESSAGE,
    EMPTY_RESPONSE_DETAIL,
    EMPTY_RESPONSE_MESSAGE,
    STOPPED_TEXT,
    ensure_terminal_feedback,
)


def test_empty_run_emits_and_persists_retryable_failure() -> None:
    events = [{"type": "done"}]

    outgoing = ensure_terminal_feedback("", events, cancelled=False)

    assert outgoing == (
        "error",
        {
            "message": EMPTY_RESPONSE_MESSAGE,
            "detail": EMPTY_RESPONSE_DETAIL,
        },
    )
    assert events[-1] == {"type": "error", **outgoing[1]}


def test_cancelled_run_emits_and_persists_stopped_message() -> None:
    events = [{"type": "tool_start", "tool": "query_ontology"}]

    outgoing = ensure_terminal_feedback("", events, cancelled=True)

    assert outgoing == (
        "text_final",
        {"text": STOPPED_TEXT, "replaces_stream": False},
    )
    assert events[-1] == {"type": "text", "text": STOPPED_TEXT}


def test_existing_answer_or_error_is_not_replaced() -> None:
    answer_events = [{"type": "done"}]
    error_events = [{"type": "error", "message": "Provider failed"}]

    assert ensure_terminal_feedback("Done", answer_events, cancelled=False) is None
    assert ensure_terminal_feedback("", error_events, cancelled=False) is None
    assert answer_events == [{"type": "done"}]
    assert error_events == [{"type": "error", "message": "Provider failed"}]


def test_a_turn_an_update_cut_off_says_so() -> None:
    events = [{"type": "tool_start", "tool": "query_ontology"}]

    outgoing = ensure_terminal_feedback("", events, cancelled=False, cut_off=True)

    assert outgoing is not None and outgoing[1]["message"] == CUT_OFF_MESSAGE
    assert events[-1]["type"] == "error"
