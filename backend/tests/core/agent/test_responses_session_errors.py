"""Provider error-envelope compatibility for native Responses sessions."""

import pytest

from backend.core.agent.loop.responses_session import _recoverable_socket_error


@pytest.mark.parametrize(
    ("detail", "expected"),
    [
        (
            {"code": "previous_response_not_found", "message": "expired"},
            "previous_response_not_found",
        ),
        (
            {"code": "websocket_connection_limit_reached"},
            "websocket_connection_limit_reached",
        ),
        (
            {
                "message": "Invalid `previous_response_id`.",
                "type": "invalid_request_error",
            },
            "invalid_previous_response_id",
        ),
        (
            {
                "message": "The previous_response_id was not found.",
                "type": "invalid_request_error",
            },
            "invalid_previous_response_id",
        ),
        (
            {"message": "Invalid model.", "type": "invalid_request_error"},
            None,
        ),
        ("Invalid `previous_response_id`.", None),
    ],
)
def test_recoverable_socket_error_envelopes(
    detail: object,
    expected: str | None,
) -> None:
    assert _recoverable_socket_error(detail) == expected


def test_pair_tool_outputs_converts_orphans() -> None:
    from backend.core.agent.loop.responses_session import pair_tool_outputs

    items = [
        {"type": "message", "role": "user", "content": "hi"},
        {"type": "function_call", "call_id": "call_a", "name": "t", "arguments": "{}"},
        {"type": "function_call_output", "call_id": "call_a", "output": "kept"},
        {"type": "function_call_output", "call_id": "call_lost", "output": "orphan text"},
    ]
    paired = pair_tool_outputs(items)
    assert paired[:3] == items[:3]
    converted = paired[3]
    assert converted["type"] == "message"
    assert converted["role"] == "user"
    assert "orphan text" in converted["content"][0]["text"]


def test_pair_tool_outputs_handles_structured_output() -> None:
    from backend.core.agent.loop.responses_session import pair_tool_outputs

    items = [
        {
            "type": "function_call_output",
            "call_id": "call_lost",
            "output": [{"type": "output_text", "text": "structured"}],
        }
    ]
    (converted,) = pair_tool_outputs(items)
    assert converted["type"] == "message"
    assert "structured" in converted["content"][0]["text"]


def test_pair_tool_outputs_noop_when_all_paired() -> None:
    from backend.core.agent.loop.responses_session import pair_tool_outputs

    items = [
        {"type": "function_call", "call_id": "call_a", "name": "t", "arguments": "{}"},
        {"type": "function_call_output", "call_id": "call_a", "output": "ok"},
    ]
    assert pair_tool_outputs(items) == items
