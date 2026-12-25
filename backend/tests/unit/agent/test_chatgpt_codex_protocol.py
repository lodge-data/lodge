"""Codex Responses payload: response_format translation."""

from __future__ import annotations

from backend.core.llm.chatgpt_codex_protocol import (
    build_payload,
    default_reasoning_effort,
    events_to_result,
    stream_event_to_chunk,
)


def test_reasoning_effort_matches_codex_model_defaults() -> None:
    assert default_reasoning_effort("gpt-5.6-sol") == "low"
    assert default_reasoning_effort("gpt-5.6-terra") == "medium"
    assert default_reasoning_effort("gpt-5.6-luna") == "medium"
    assert default_reasoning_effort("gpt-5.5") == "medium"
    assert default_reasoning_effort("gpt-5.3-codex-spark") == "high"

    assert _payload(None)["reasoning"] == {"effort": "medium"}


def _payload(response_format) -> dict:
    return build_payload(
        model="gpt-5.4-mini",
        messages=[{"role": "system", "content": "s"}, {"role": "user", "content": "u"}],
        tools=None,
        max_tokens=None,
        stream=True,
        response_format=response_format,
    )


def test_json_schema_response_format_becomes_text_format() -> None:
    schema = {"type": "object", "properties": {"name": {"type": "string"}}}

    payload = _payload({"type": "json_schema", "json_schema": {"name": "doc", "schema": schema}})

    assert payload["text"]["format"] == {
        "type": "json_schema",
        "name": "doc",
        "schema": schema,
        "strict": False,
    }


def test_strict_flag_is_carried_through() -> None:
    payload = _payload(
        {
            "type": "json_schema",
            "json_schema": {"name": "doc", "schema": {"type": "object"}, "strict": True},
        }
    )

    assert payload["text"]["format"]["strict"] is True


def test_json_object_and_absent_formats() -> None:
    assert _payload({"type": "json_object"})["text"]["format"] == {"type": "json_object"}
    # None / malformed formats leave the payload without a text constraint,
    # preserving the previous behavior for plain-text calls.
    assert "text" not in _payload(None)
    assert "text" not in _payload({"type": "json_schema", "json_schema": {}})


def test_multimodal_chat_parts_become_responses_input_images() -> None:
    payload = build_payload(
        model="gpt-5.4-mini",
        messages=[
            {"role": "system", "content": "s"},
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "Inspect this render."},
                    {
                        "type": "image_url",
                        "image_url": {
                            "url": "data:image/png;base64,aGVsbG8=",
                            "detail": "high",
                        },
                    },
                ],
            },
        ],
        tools=None,
        max_tokens=None,
        stream=True,
        response_format=None,
    )

    content = payload["input"][0]["content"]
    assert content == [
        {"type": "input_text", "text": "Inspect this render."},
        {
            "type": "input_image",
            "image_url": "data:image/png;base64,aGVsbG8=",
            "detail": "high",
        },
    ]


def test_completed_response_id_is_preserved_for_provenance() -> None:
    result = events_to_result(
        [
            {
                "type": "response.completed",
                "response": {
                    "id": "resp_visual_123",
                    "output": [
                        {
                            "type": "message",
                            "content": [{"type": "output_text", "text": "done"}],
                        }
                    ],
                },
            }
        ],
        "gpt-5.5",
    )

    assert result.id == "resp_visual_123"
    assert result.choices[0].message.content == "done"


def test_completed_response_usage_is_preserved_for_goal_accounting() -> None:
    completed_event = {
        "type": "response.completed",
        "response": {
            "id": "resp_usage_123",
            "status": "completed",
            "output": [],
            "usage": {
                "input_tokens": 1200,
                "output_tokens": 345,
                "total_tokens": 1545,
                "input_tokens_details": {"cached_tokens": 800},
                "output_tokens_details": {"reasoning_tokens": 210},
            },
        },
    }

    result = events_to_result([completed_event], "gpt-5.5")
    chunk = stream_event_to_chunk(completed_event, "gpt-5.5")

    assert result.usage.prompt_tokens == 1200
    assert result.usage.completion_tokens == 345
    assert result.usage.total_tokens == 1545
    assert result.usage.prompt_tokens_details.cached_tokens == 800
    assert result.usage.completion_tokens_details.reasoning_tokens == 210
    assert chunk is not None
    assert chunk.choices == []
    assert chunk.usage.prompt_tokens == 1200
    assert chunk.usage.completion_tokens == 345


def test_completed_response_without_usage_does_not_emit_empty_usage_chunk() -> None:
    event = {
        "type": "response.completed",
        "response": {"id": "resp_no_usage", "status": "completed", "output": []},
    }

    assert events_to_result([event], "gpt-5.5").usage is None
    assert stream_event_to_chunk(event, "gpt-5.5") is None


def test_orphan_tool_output_becomes_transcript_context() -> None:
    payload = build_payload(
        model="gpt-5.4-mini",
        messages=[
            {"role": "user", "content": "Continue."},
            {
                "role": "tool",
                "tool_call_id": "call-compacted-away",
                "content": '{"created": 15}',
            },
        ],
        tools=None,
        max_tokens=None,
        stream=True,
        response_format=None,
    )

    assert [item.get("type") for item in payload["input"]] == [None, None]
    transcript = payload["input"][1]
    assert transcript["role"] == "user"
    assert "assistant function call is not present" in transcript["content"][0]["text"]
    assert '{"created": 15}' in transcript["content"][0]["text"]


def test_paired_tool_call_and_output_remain_structured() -> None:
    payload = build_payload(
        model="gpt-5.4-mini",
        messages=[
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": "call-present",
                        "type": "function",
                        "function": {"name": "write_records", "arguments": "{}"},
                    }
                ],
            },
            {
                "role": "tool",
                "tool_call_id": "call-present",
                "content": '{"created": 15}',
            },
        ],
        tools=None,
        max_tokens=None,
        stream=True,
        response_format=None,
    )

    assert payload["input"] == [
        {
            "type": "function_call",
            "call_id": "call-present",
            "name": "write_records",
            "arguments": "{}",
        },
        {
            "type": "function_call_output",
            "call_id": "call-present",
            "output": '{"created": 15}',
        },
    ]


def test_truncated_stream_reports_length_so_the_loop_can_explain_itself() -> None:
    """Without this the Responses stream dropped ``incomplete_details``, so a
    tool call cut off at the output limit reached the agent loop looking
    exactly like malformed JSON."""

    event = {
        "type": "response.completed",
        "response": {
            "id": "resp_truncated",
            "status": "incomplete",
            "incomplete_details": {"reason": "max_output_tokens"},
            "output": [],
        },
    }

    chunk = stream_event_to_chunk(event, "gpt-5.5")

    assert chunk is not None
    assert chunk.choices[0].finish_reason == "length"
    assert events_to_result([event], "gpt-5.5").choices[0].finish_reason == "length"
