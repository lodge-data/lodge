"""Regression coverage for agent-loop execution behavior."""

# ruff: noqa: F403,F405,I001

from __future__ import annotations

from backend.tests.core.agent.agent_loop_regression_helpers import *  # noqa: F403


def _assert_model_history_result(
    message: dict,
    expected_result: dict,
    *,
    tool_name: str,
    tool_call_id: str = "call-1",
) -> None:
    payload = json.loads(message["content"])
    assert payload.pop("_agent_runtime") == {
        "tool_name": tool_name,
        "tool_call_id": tool_call_id,
    }
    assert payload == expected_result


@pytest.mark.asyncio
async def test_agent_loop_streams_text_deltas_before_text_final() -> None:
    streams = [
        [
            _chunk(text="Done: part one. "),
            _chunk(text="Part two "),
            _chunk(text="and part three."),
        ]
    ]
    fake_client = FakeClient(streams)
    loop = AgentLoop(
        api_key="test-key",
        model="test-model",
        tools=[],
        system_prompt="Agent test prompt",
    )
    loop._client = fake_client  # type: ignore[attr-defined]

    events = [event async for event in loop.run([{"role": "user", "content": "summarize"}])]
    event_types = [event.type for event in events]
    final_events = [event for event in events if event.type == "text_final"]

    assert "text_delta" in event_types
    assert event_types.index("text_delta") < event_types.index("text_final")
    assert len(final_events) == 1
    assert final_events[0].data["text"] == "Done: part one. Part two and part three."
    assert delta_text_from_events(events) == final_events[0].data["text"]
    assert final_events[0].data["replaces_stream"] is False
    assert event_types[-1] == "done"


@pytest.mark.asyncio
async def test_agent_loop_streams_narration_deltas_before_tool_start() -> None:
    tool = RecordingTool()
    streams = [
        [
            _chunk(text="Checking the workspace now.\n"),
            _chunk(
                tool_call=_tool_call(
                    "call-1",
                    "record_qda_step",
                    '{"step": 1}',
                )
            ),
        ],
        [_chunk(text="Done: the step is recorded.")],
    ]
    fake_client = FakeClient(streams)
    loop = AgentLoop(
        api_key="test-key",
        model="test-model",
        tools=[tool],
        system_prompt="Agent test prompt",
    )
    loop._client = fake_client  # type: ignore[attr-defined]

    events = [event async for event in loop.run([{"role": "user", "content": "Run it"}])]
    event_types = [event.type for event in events]
    narration_deltas = [
        event.data["text"]
        for event in events[: event_types.index("tool_start")]
        if event.type == "text_delta"
    ]
    final_event = next(event for event in events if event.type == "text_final")

    assert "".join(narration_deltas) == "Checking the workspace now.\n"
    assert final_event.data["text"] == "Done: the step is recorded."
    assert final_event.data["replaces_stream"] is False
    assert "Checking the workspace" not in final_event.data["text"]


@pytest.mark.asyncio
async def test_agent_loop_marks_returned_error_payload_as_tool_error() -> None:
    tool = ReturningErrorTool()
    streams = [
        [
            _chunk(
                tool_call=_tool_call(
                    "call-1",
                    "query_project_sql",
                    '{"sql": "select count(*)"}',
                )
            )
        ],
        [_chunk(text="Done: I could not run the query because it did not reference a table.")],
    ]
    fake_client = FakeClient(streams)
    loop = AgentLoop(
        api_key="test-key",
        model="test-model",
        tools=[tool],
        system_prompt="Agent test prompt",
    )
    loop._client = fake_client  # type: ignore[attr-defined]

    events = [event async for event in loop.run([{"role": "user", "content": "Query it"}])]
    tool_result = next(event for event in events if event.type == "tool_result")
    tool_messages = [message for message in loop.full_messages if message["role"] == "tool"]

    assert tool_result.data["is_error"] is True
    assert tool_result.data["result"] == {
        "error": "Query must reference at least one project data table.",
        "error_kind": "invalid_args",
        "retryable": False,
    }
    _assert_model_history_result(
        tool_messages[0],
        tool_result.data["result"],
        tool_name="query_project_sql",
    )


@pytest.mark.asyncio
async def test_agent_loop_preserves_exception_tool_error_payload() -> None:
    tool = RaisingTool()
    streams = [
        [
            _chunk(
                tool_call=_tool_call(
                    "call-1",
                    "query_project_sql",
                    '{"sql": "select * from t"}',
                )
            )
        ],
        [_chunk(text="Done: I could not run the query because the tool failed.")],
    ]
    fake_client = FakeClient(streams)
    loop = AgentLoop(
        api_key="test-key",
        model="test-model",
        tools=[tool],
        system_prompt="Agent test prompt",
    )
    loop._client = fake_client  # type: ignore[attr-defined]

    events = [event async for event in loop.run([{"role": "user", "content": "Query it"}])]
    tool_result = next(event for event in events if event.type == "tool_result")
    tool_messages = [message for message in loop.full_messages if message["role"] == "tool"]

    assert tool_result.data["is_error"] is True
    assert tool_result.data["result"] == {
        "error": "database connection failed",
        "error_kind": "infra",
        "retryable": True,
    }
    _assert_model_history_result(
        tool_messages[0],
        tool_result.data["result"],
        tool_name="query_project_sql",
    )


@pytest.mark.asyncio
async def test_agent_loop_serializes_json_unsafe_success_payloads() -> None:
    tool = ReturningDatetimeTool()
    streams = [
        [
            _chunk(
                tool_call=_tool_call(
                    "call-1",
                    "query_project_sql",
                    '{"sql": "select created_at"}',
                )
            )
        ],
        [_chunk(text="Done: I found the timestamp.")],
    ]
    fake_client = FakeClient(streams)
    loop = AgentLoop(
        api_key="test-key",
        model="test-model",
        tools=[tool],
        system_prompt="Agent test prompt",
    )
    loop._client = fake_client  # type: ignore[attr-defined]

    events = [event async for event in loop.run([{"role": "user", "content": "Query it"}])]
    tool_result = next(event for event in events if event.type == "tool_result")
    tool_messages = [message for message in loop.full_messages if message["role"] == "tool"]

    assert tool_result.data["is_error"] is False
    assert tool_result.data["result"] == {"rows": [{"created_at": "2026-05-29 00:00:00+00:00"}]}
    _assert_model_history_result(
        tool_messages[0],
        {"rows": [{"created_at": "2026-05-29 00:00:00+00:00"}]},
        tool_name="query_project_sql",
    )


@pytest.mark.asyncio
async def test_agent_loop_uses_llm_summary_without_leaking_internal_fields() -> None:
    tool = SummaryOverrideTool()
    streams = [
        [_chunk(tool_call=_tool_call("call-1", "query_project_sql", "{}"))],
        [_chunk(text="Done: I found two rows.")],
    ]
    fake_client = FakeClient(streams)
    loop = AgentLoop(
        api_key="test-key",
        model="test-model",
        tools=[tool],
        system_prompt="Agent test prompt",
    )
    loop._client = fake_client  # type: ignore[attr-defined]

    events = [event async for event in loop.run([{"role": "user", "content": "Query it"}])]
    tool_result = next(event for event in events if event.type == "tool_result")
    tool_messages = [message for message in loop.full_messages if message["role"] == "tool"]

    assert tool_result.data["is_error"] is False
    assert tool_result.data["result"] == {"rows": [{"name": "Ada"}, {"name": "Grace"}]}
    assert tool_messages[0]["content"].startswith("Two named rows returned.\n\n")
    assert (
        'Agent runtime provenance: {"tool_name": "query_project_sql", "tool_call_id": "call-1"}'
    ) in tool_messages[0]["content"]


@pytest.mark.asyncio
async def test_agent_loop_rejects_mutation_without_provenance_marker() -> None:
    tool = ContractMutationTool(emit_marker=False)
    streams = [
        [
            _chunk(
                tool_call=_tool_call(
                    "call-1",
                    "control_document_workspace",
                    '{"action": "append_text"}',
                )
            )
        ],
        [_chunk(text="Done: the write was rejected.")],
    ]
    fake_client = FakeClient(streams)
    loop = AgentLoop(
        api_key="test-key",
        model="test-model",
        tools=[tool],
        system_prompt="Agent test prompt",
        permission_mode="auto",
    )
    loop._client = fake_client  # type: ignore[attr-defined]

    events = [event async for event in loop.run([{"role": "user", "content": "Append it"}])]
    tool_result = next(event for event in events if event.type == "tool_result")
    tool_messages = [message for message in loop.full_messages if message["role"] == "tool"]

    assert tool_result.data["is_error"] is True
    error_text = tool_result.data["result"]["error"]
    assert error_text.startswith(
        "control_document_workspace completed a content write mutation without "
        "required provenance; write rejected by the agent provenance contract."
    )
    # The rejection must be actionable: it names the evidence parameter and
    # shows the exact ref shape plus an example the agent can copy.
    assert "source_refs / asset_refs" in error_text
    assert '{"kind": ' in error_text
    assert '[{"kind": "document", "id": ' in error_text
    assert tool_result.data["result"]["error_kind"] == "contract"
    assert tool_result.data["result"]["retryable"] is False
    _assert_model_history_result(
        tool_messages[0],
        tool_result.data["result"],
        tool_name="control_document_workspace",
    )


@pytest.mark.asyncio
async def test_agent_loop_passes_invocation_context_to_mutating_tool() -> None:
    tool = ContractMutationTool(emit_marker=True)
    conversation_id = uuid.uuid4()
    user_id = uuid.uuid4()
    streams = [
        [
            _chunk(
                tool_call=_tool_call(
                    "call-1",
                    "control_document_workspace",
                    '{"action": "append_text"}',
                )
            )
        ],
        [_chunk(text="Done: the write was recorded.")],
    ]
    fake_client = FakeClient(streams)
    loop = AgentLoop(
        api_key="test-key",
        model="test-model",
        tools=[tool],
        system_prompt="Agent test prompt",
        conversation_id=conversation_id,
        user_id=user_id,
        permission_mode="auto",
    )
    loop._client = fake_client  # type: ignore[attr-defined]

    events = [event async for event in loop.run([{"role": "user", "content": "Append it"}])]
    tool_result = next(event for event in events if event.type == "tool_result")

    assert tool_result.data["is_error"] is False
    assert tool_result.data["result"] == {"ok": True}
    assert tool.seen_context is not None
    assert tool.seen_context.conversation_id == conversation_id
    assert tool.seen_context.user_id == user_id
    assert tool.seen_context.model_id == "test-model"
    assert tool.seen_context.tool_name == "control_document_workspace"
    assert tool.seen_context.tool_call_id == "call-1"
    assert tool.seen_context.turn_index == 1


@pytest.mark.asyncio
async def test_agent_loop_leaves_sql_recovery_to_the_model() -> None:
    tool = ReturningParserErrorTool()
    streams = [
        [
            _chunk(
                tool_call=_tool_call(
                    "call-1",
                    "query_project_sql",
                    '{"sql": "select * from data_a1b2c3d4_contacts limit 1;"}',
                )
            )
        ],
        [
            _chunk(
                tool_call=_tool_call(
                    "call-2",
                    "query_project_sql",
                    '{"sql": "select * from data_a1b2c3d4_contacts limit 2;"}',
                )
            )
        ],
        [
            _chunk(
                tool_call=_tool_call(
                    "call-3",
                    "query_project_sql",
                    '{"sql": "select * from data_a1b2c3d4_contacts limit 3;"}',
                )
            )
        ],
        [
            _chunk(
                tool_call=_tool_call(
                    "call-4",
                    "query_project_sql",
                    '{"sql": "select * from data_a1b2c3d4_contacts limit 4;"}',
                )
            )
        ],
        [_chunk(text="The query still fails; here is the exact parser error.")],
    ]
    fake_client = FakeClient(streams)
    loop = AgentLoop(
        api_key="test-key",
        model="test-model",
        tools=[tool],
        system_prompt="Agent test prompt",
    )
    loop._client = fake_client  # type: ignore[attr-defined]

    events = [event async for event in loop.run([{"role": "user", "content": "Query it"}])]
    text = final_text_from_events(events)
    tool_results = [event for event in events if event.type == "tool_result"]

    assert len(tool.calls) == 4
    assert len(tool_results) == 4
    assert text == "The query still fails; here is the exact parser error."
    assert events[-1].type == "done"


@pytest.mark.asyncio
async def test_agent_loop_allows_build_tool_final_without_source_refs() -> None:
    tool = RecordingTool()
    streams = [
        [_chunk(tool_call=_tool_call("call-1", "record_qda_step", '{"step": 1}'))],
        [_chunk(text="Done: I rewrote the transform source in the workspace.")],
    ]
    fake_client = FakeClient(streams)
    loop = AgentLoop(
        api_key="test-key",
        model="test-model",
        tools=[tool],
        system_prompt="Agent test prompt",
    )
    loop._client = fake_client  # type: ignore[attr-defined]

    events = [event async for event in loop.run([{"role": "user", "content": "Rewrite it"}])]
    text = final_text_from_events(events)

    assert text == "Done: I rewrote the transform source in the workspace."


@pytest.mark.asyncio
async def test_agent_loop_blocks_uncited_evidence_from_source_ref_required_tool() -> None:
    tool = UncitedEvidenceTool()
    streams = [
        [_chunk(tool_call=_tool_call("call-1", "query_ontology", "{}"))],
        [_chunk(text="Done: I could not use uncited ontology evidence.")],
    ]
    fake_client = FakeClient(streams)
    loop = AgentLoop(
        api_key="test-key",
        model="test-model",
        tools=[tool],
        system_prompt="Agent test prompt",
    )
    loop._client = fake_client  # type: ignore[attr-defined]

    events = [event async for event in loop.run([{"role": "user", "content": "Who?"}])]
    tool_result = next(event for event in events if event.type == "tool_result")
    tool_messages = [message for message in loop.full_messages if message["role"] == "tool"]

    assert tool_result.data["is_error"] is True
    assert tool_result.data["result"] == {
        "error": (
            "query_ontology returned evidence without source_refs; "
            "this violates the agent citation contract."
        ),
        "error_kind": "contract",
        "retryable": False,
    }
    _assert_model_history_result(
        tool_messages[0],
        tool_result.data["result"],
        tool_name="query_ontology",
    )


@pytest.mark.asyncio
async def test_agent_loop_allows_empty_result_without_source_refs() -> None:
    tool = EmptyCitedTool()
    streams = [
        [_chunk(tool_call=_tool_call("call-1", "query_ontology", "{}"))],
        [_chunk(text="Done: no matching entities were found.")],
    ]
    fake_client = FakeClient(streams)
    loop = AgentLoop(
        api_key="test-key",
        model="test-model",
        tools=[tool],
        system_prompt="Agent test prompt",
    )
    loop._client = fake_client  # type: ignore[attr-defined]

    events = [event async for event in loop.run([{"role": "user", "content": "Who?"}])]
    tool_result = next(event for event in events if event.type == "tool_result")

    assert tool_result.data["is_error"] is False
    assert tool_result.data["result"] == {"entities": [], "total": 0}
    assert events[-1].type == "done"
    assert loop.final_claim_citations == []


@pytest.mark.asyncio
async def test_agent_loop_delivers_a_result_the_tool_declared_uncitable() -> None:
    """The contract blocks evidence a tool *could* have cited and did not. A
    result with no addressable asset behind it is not that: withholding it made
    every ontology aggregate permanently impossible, because the agent cannot
    supply source_refs it does not produce. The declaration is tool-authored,
    never agent-supplied, so it cannot be used to smuggle uncited evidence.
    """
    tool = DeclaredUncitableTool()
    streams = [
        [_chunk(tool_call=_tool_call("call-1", "query_ontology", "{}"))],
        [_chunk(text="Done: two people.")],
    ]
    fake_client = FakeClient(streams)
    loop = AgentLoop(
        api_key="test-key",
        model="test-model",
        tools=[tool],
        system_prompt="Agent test prompt",
    )
    loop._client = fake_client  # type: ignore[attr-defined]

    events = [event async for event in loop.run([{"role": "user", "content": "Who?"}])]
    tool_result = next(event for event in events if event.type == "tool_result")

    assert tool_result.data["is_error"] is False
    assert tool_result.data["result"]["rows"] == [{"entity_type": "person", "n": 2}]
    # The reason reaches the agent, so it knows how to make the next read citeable.
    assert tool_result.data["result"][SOURCE_REFS_UNAVAILABLE_KEY]
    assert events[-1].type == "done"
    assert loop.final_claim_citations == []


@pytest.mark.asyncio
async def test_agent_loop_surfaces_provider_quota_errors() -> None:
    fake_client = FakeClient(
        [
            RuntimeError(
                "Error code: 429 - [{'error': {'status': 'RESOURCE_EXHAUSTED', "
                "'message': 'Your prepayment credits are depleted.'}}]"
            )
        ]
    )
    loop = AgentLoop(
        api_key="test-key",
        model="gemini-test-model",
        tools=[],
        system_prompt="Agent test prompt",
    )
    loop._client = fake_client  # type: ignore[attr-defined]

    events = [event async for event in loop.run([{"role": "user", "content": "research"}])]

    assert events[-1].type == "error"
    assert events[-1].data["message"] == (
        "The selected model provider rejected the request because its "
        "prepayment credits are depleted."
    )


@pytest.mark.asyncio
async def test_agent_loop_surfaces_plain_http_rate_limit_errors() -> None:
    fake_client = FakeClient(
        [
            RuntimeError(
                "Client error '429 Too Many Requests' for url "
                "'https://chatgpt.com/backend-api/codex/responses'"
            )
        ]
    )
    loop = AgentLoop(
        api_key="test-key",
        model="codex-test-model",
        tools=[],
        system_prompt="Agent test prompt",
    )
    loop._client = fake_client  # type: ignore[attr-defined]

    events = [event async for event in loop.run([{"role": "user", "content": "research"}])]

    assert events[-1].type == "error"
    assert events[-1].data["message"] == (
        "The selected model provider rejected the request because of a quota or rate-limit error."
    )


@pytest.mark.asyncio
async def test_agent_loop_reports_truncated_tool_arguments_instead_of_running_empty() -> None:
    """A turn cut off at ``max_tokens`` leaves half a JSON payload behind.

    Running the tool on the ``{}`` that failed to parse surfaces as a
    confusing "missing required field", which the model then tries to fix by
    resending an equally oversized call. It has to be told what actually
    happened.
    """

    tool = RecordingTool()
    streams = [
        [
            _chunk(
                tool_call=_tool_call(
                    "call-1",
                    "record_qda_step",
                    '{"step": 1, "notes": "the payload stops mid',
                ),
                finish_reason="length",
            )
        ],
        [_chunk(text="Done: I resent the call with a smaller payload.")],
    ]
    fake_client = FakeClient(streams)
    loop = AgentLoop(
        api_key="test-key",
        model="test-model",
        tools=[tool],
        system_prompt="Agent test prompt",
    )
    loop._client = fake_client  # type: ignore[attr-defined]

    events = [event async for event in loop.run([{"role": "user", "content": "Record it"}])]
    tool_result = next(event for event in events if event.type == "tool_result")

    assert tool.calls == []
    assert tool_result.data["is_error"] is True
    assert tool_result.data["result"]["error_kind"] == "tool_arguments_truncated"
    assert tool_result.data["result"]["retryable"] is True
    assert "output limit" in tool_result.data["result"]["error"]


@pytest.mark.asyncio
async def test_agent_loop_reports_malformed_tool_arguments_distinctly() -> None:
    tool = RecordingTool()
    streams = [
        [
            _chunk(
                tool_call=_tool_call("call-1", "record_qda_step", "not json at all"),
                finish_reason="tool_calls",
            )
        ],
        [_chunk(text="Done: I resent the call with valid arguments.")],
    ]
    fake_client = FakeClient(streams)
    loop = AgentLoop(
        api_key="test-key",
        model="test-model",
        tools=[tool],
        system_prompt="Agent test prompt",
    )
    loop._client = fake_client  # type: ignore[attr-defined]

    events = [event async for event in loop.run([{"role": "user", "content": "Record it"}])]
    tool_result = next(event for event in events if event.type == "tool_result")

    assert tool.calls == []
    assert tool_result.data["result"]["error_kind"] == "tool_arguments_invalid"
