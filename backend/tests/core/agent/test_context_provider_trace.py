"""Raw provider evidence retained by context benchmarks."""

from __future__ import annotations

import json

from backend.core.agent.evals.context_benchmark import (
    NativeResponsesTransport,
    _provider_duplicates,
)


def _transport(prompt_cache_key: str) -> NativeResponsesTransport:
    return NativeResponsesTransport(
        api_key="",
        base_url=None,
        provider="chatgpt_codex",
        model="gpt-test",
        instructions="Work.",
        prompt_cache_key=prompt_cache_key,
        compact_threshold=90_000,
        supports_reasoning=True,
    )


def test_native_provider_call_trace_comes_from_raw_websocket_events() -> None:
    transport = _transport("trace-test")
    transport.observe_provider_event(
        json.dumps(
            {
                "type": "response.output_item.added",
                "output_index": 1,
                "item": {
                    "type": "function_call",
                    "call_id": "call-provider-1",
                    "name": "fetch_record",
                    "arguments": "",
                },
            }
        )
    )
    transport.observe_provider_event(
        json.dumps(
            {
                "type": "response.function_call_arguments.delta",
                "output_index": 1,
                "delta": '{"record_id":"echo"}',
            }
        )
    )
    transport.observe_provider_event(
        json.dumps(
            {
                "type": "response.output_item.added",
                "output_index": 2,
                "item": {
                    "type": "function_call",
                    "call_id": "call-provider-2",
                    "name": "fetch_record",
                    "arguments": "",
                },
            }
        )
    )
    transport.observe_provider_event(
        json.dumps(
            {
                "type": "response.function_call_arguments.done",
                "output_index": 2,
                "arguments": '{"record_id":"echo"}',
            }
        )
    )

    assert transport.completed_provider_calls() == (
        {
            "output_index": 1,
            "call_id": "call-provider-1",
            "name": "fetch_record",
            "arguments": '{"record_id":"echo"}',
        },
        {
            "output_index": 2,
            "call_id": "call-provider-2",
            "name": "fetch_record",
            "arguments": '{"record_id":"echo"}',
        },
    )


def test_native_provider_trace_retains_complete_compaction_item() -> None:
    transport = _transport("compaction-trace-test")
    compaction = {
        "type": "compaction",
        "id": "cmp-1",
        "encrypted_content": "opaque-provider-state",
        "extra_provider_field": {"preserve": [1, 2, 3]},
    }
    transport.observe_provider_event(
        json.dumps(
            {
                "type": "response.completed",
                "response": {"id": "resp-1", "output": [compaction]},
            }
        )
    )

    assert transport.completed_provider_compactions() == (compaction,)


def test_native_provider_trace_accepts_internal_compaction_summary_once() -> None:
    transport = _transport("compaction-summary-test")
    compaction = {
        "type": "compaction_summary",
        "id": "cmp-summary-1",
        "encrypted_content": "opaque-provider-state",
    }
    transport.observe_provider_event(
        json.dumps(
            {
                "type": "response.output_item.added",
                "output_index": 0,
                "item": compaction,
            }
        )
    )
    transport.observe_provider_event(
        json.dumps(
            {
                "type": "response.completed",
                "response": {"id": "resp-1", "output": [compaction]},
            }
        )
    )

    assert transport.completed_provider_compactions() == (compaction,)


def test_provider_duplicates_are_scoped_to_one_response_turn() -> None:
    calls = [
        {"turn": 1, "name": "fetch", "arguments": '{"id":"a"}', "call_id": "one"},
        {"turn": 1, "name": "fetch", "arguments": '{"id":"a"}', "call_id": "two"},
        {"turn": 2, "name": "fetch", "arguments": '{"id":"a"}', "call_id": "three"},
    ]

    assert _provider_duplicates(calls) == (
        {
            "turn": 1,
            "name": "fetch",
            "arguments": '{"id":"a"}',
            "call_ids": ["one", "two"],
        },
    )
