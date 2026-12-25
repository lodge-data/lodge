"""Quality-first live comparison of Lodge agent context transports."""

from __future__ import annotations

import json
import time
from collections import Counter
from dataclasses import asdict, dataclass
from typing import Any, Protocol

from backend.core.agent.evals.context_cases import ContextEvalCase
from backend.core.agent.evals.context_lifecycle import ScriptedToolState
from backend.core.agent.evals.context_provider_trace import MeteredSocket as _MeteredSocket
from backend.core.agent.evals.context_provider_trace import ProviderTrace
from backend.core.agent.evals.context_provider_trace import (
    provider_duplicates as _provider_duplicates,
)
from backend.core.agent.loop.responses_session import ResponsesWebSocketSession
from backend.core.llm.chatgpt_codex import AsyncChatGPTCodexClient
from backend.core.llm.chatgpt_codex_protocol import build_payload


@dataclass(frozen=True)
class UsageMetric:
    input_tokens: int = 0
    cached_input_tokens: int = 0
    output_tokens: int = 0
    reasoning_output_tokens: int = 0


@dataclass(frozen=True)
class TurnMetric:
    elapsed_seconds: float
    outbound_bytes: int
    usage: UsageMetric


@dataclass(frozen=True)
class ContextEvalResult:
    case_id: str
    transport: str
    passed: bool
    expected_calls: tuple[str, ...]
    actual_calls: tuple[str, ...]
    model_calls: tuple[str, ...]
    provider_calls: tuple[dict[str, Any], ...]
    provider_compactions: tuple[dict[str, Any], ...]
    provider_duplicate_calls: tuple[dict[str, Any], ...]
    coalesced_duplicate_calls: tuple[str, ...]
    missing_calls: tuple[str, ...]
    duplicate_calls: tuple[str, ...]
    unexpected_calls: tuple[str, ...]
    invalid_state_transitions: tuple[str, ...]
    final_exact: bool
    task_exact: bool
    native_compaction_required: bool
    native_compaction_observed: bool
    expected_final: dict[str, Any]
    actual_final: dict[str, Any] | None
    final_text: str
    transcript: tuple[dict[str, Any], ...]
    turns: tuple[TurnMetric, ...]
    elapsed_seconds: float
    outbound_bytes: int
    usage: UsageMetric
    used_previous_response_turns: int
    full_context_turns: int
    effective_compact_threshold: int | None

    def artifact(self) -> dict[str, Any]:
        return asdict(self)


class ContextTransport(Protocol):
    name: str
    last_outbound_bytes: int
    used_previous_response_turns: int
    full_context_turns: int

    @property
    def effective_compact_threshold(self) -> int | None: ...

    def completed_provider_calls(self) -> tuple[dict[str, Any], ...]: ...

    def completed_provider_compactions(self) -> tuple[dict[str, Any], ...]: ...

    async def create_stream(
        self,
        *,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        max_output_tokens: int,
    ) -> Any: ...

    async def close(self) -> None: ...


class LegacyFullHistoryTransport:
    """The pre-native ChatGPT Codex HTTP behavior, retained as an eval arm."""

    name = "legacy_full_history_http"
    used_previous_response_turns = 0

    @property
    def effective_compact_threshold(self) -> int | None:
        return None

    def __init__(self, *, model: str) -> None:
        self._model = model
        self._client = AsyncChatGPTCodexClient()
        self.last_outbound_bytes = 0
        self.full_context_turns = 0

    async def create_stream(
        self,
        *,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        max_output_tokens: int,
    ) -> Any:
        payload = build_payload(
            model=self._model,
            messages=messages,
            tools=tools,
            max_tokens=max_output_tokens,
            stream=True,
            response_format=None,
        )
        self.full_context_turns += 1
        self.last_outbound_bytes = _json_bytes(payload)
        return await self._client.chat.completions.create(
            model=self._model,
            messages=messages,
            tools=tools,
            max_tokens=max_output_tokens,
            stream=True,
            stream_options={"include_usage": True},
        )

    async def close(self) -> None:
        return None

    def completed_provider_calls(self) -> tuple[dict[str, Any], ...]:
        # The legacy SSE adapter does not retain a separate terminal response
        # object. ``model_calls`` remains its authoritative emitted-call trace.
        return ()

    def completed_provider_compactions(self) -> tuple[dict[str, Any], ...]:
        return ()


class NativeResponsesTransport(ResponsesWebSocketSession):
    name = "native_responses_websocket"

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.last_outbound_bytes = 0
        self.used_previous_response_turns = 0
        self.full_context_turns = 0
        self._provider_trace = ProviderTrace()

    async def _connect(self) -> Any:
        socket = await super()._connect()
        if isinstance(socket, _MeteredSocket):
            return socket
        metered = _MeteredSocket(socket, self)
        self._socket = metered  # type: ignore[assignment]
        return metered

    async def create_stream(
        self,
        *,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        max_output_tokens: int,
    ) -> Any:
        self.last_outbound_bytes = 0
        self._provider_trace.reset()
        return await super().create_stream(
            messages=messages,
            tools=tools,
            max_output_tokens=max_output_tokens,
        )

    def observe_provider_event(self, raw: Any) -> None:
        self._provider_trace.observe(raw)

    def completed_provider_calls(self) -> tuple[dict[str, Any], ...]:
        return self._provider_trace.calls()

    def completed_provider_compactions(self) -> tuple[dict[str, Any], ...]:
        return (
            *self._provider_trace.compactions(),
            *self.completed_standalone_compactions(),
        )


def create_transport(
    *,
    transport: str,
    model: str,
    instructions: str,
    prompt_cache_key: str,
    compact_threshold: int,
) -> ContextTransport:
    if transport == "legacy":
        return LegacyFullHistoryTransport(model=model)
    if transport == "native":
        return NativeResponsesTransport(
            api_key="",
            base_url=None,
            provider="chatgpt_codex",
            model=model,
            instructions=instructions,
            prompt_cache_key=prompt_cache_key,
            compact_threshold=compact_threshold,
            supports_reasoning=True,
        )
    raise ValueError(f"unknown transport {transport!r}")


async def run_context_case(
    case: ContextEvalCase,
    transport: ContextTransport,
    *,
    max_output_tokens: int = 4_000,
) -> ContextEvalResult:
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": case.instructions},
        {"role": "user", "content": case.user_prompt},
    ]
    tool_schema = [case.tool.chat_schema()]
    turns: list[TurnMetric] = []
    executed_calls: list[str] = []
    scripted_state = ScriptedToolState(case)
    model_calls: list[str] = []
    coalesced_duplicate_calls: list[str] = []
    provider_calls: list[dict[str, Any]] = []
    provider_compactions: list[dict[str, Any]] = []
    final_text = ""
    started_run = time.perf_counter()
    try:
        for turn_number in range(1, case.max_turns + 1):
            started_turn = time.perf_counter()
            stream = await transport.create_stream(
                messages=messages,
                tools=tool_schema,
                max_output_tokens=max_output_tokens,
            )
            text, tool_calls, usage = await _consume_stream(stream)
            provider_calls.extend(
                {"turn": turn_number, **call} for call in transport.completed_provider_calls()
            )
            provider_compactions.extend(
                {"turn": turn_number, **item} for item in transport.completed_provider_compactions()
            )
            turns.append(
                TurnMetric(
                    elapsed_seconds=time.perf_counter() - started_turn,
                    outbound_bytes=transport.last_outbound_bytes,
                    usage=usage,
                )
            )
            if not tool_calls:
                final_text = text
                messages.append({"role": "assistant", "content": text})
                break
            messages.append(_assistant_tool_message(text, tool_calls))
            response_results: dict[tuple[str, str], dict[str, Any]] = {}
            for call in tool_calls:
                if call["name"] != case.tool.name:
                    marker = f"unexpected-tool:{call['name']}"
                    model_calls.append(marker)
                    executed_calls.append(marker)
                    _append_tool_result(messages, call["id"], {"error": marker})
                    continue
                try:
                    arguments = json.loads(call["arguments"])
                except json.JSONDecodeError:
                    model_calls.append("invalid-json")
                    executed_calls.append("invalid-json")
                    _append_tool_result(messages, call["id"], {"error": "invalid-json"})
                    continue
                argument = arguments.get(case.tool.argument_name)
                if not isinstance(argument, str):
                    model_calls.append("missing-argument")
                    executed_calls.append("missing-argument")
                    _append_tool_result(messages, call["id"], {"error": "missing-argument"})
                    continue
                model_calls.append(argument)
                signature = (
                    call["name"],
                    json.dumps(arguments, sort_keys=True, separators=(",", ":")),
                )
                result = response_results.get(signature)
                if result is None:
                    executed_calls.append(argument)
                    try:
                        result = scripted_state.resolve(argument)
                    except ValueError as exc:
                        result = {"error": str(exc)}
                    response_results[signature] = result
                else:
                    coalesced_duplicate_calls.append(argument)
                _append_tool_result(messages, call["id"], result)
    finally:
        await transport.close()

    parsed_final = _parse_final(final_text)
    expected_calls = case.expected_calls
    actual_calls = tuple(executed_calls)
    emitted_calls = tuple(model_calls)
    missing = _missing_occurrences(expected_calls, actual_calls)
    duplicates = _excess_expected_occurrences(expected_calls, emitted_calls)
    provider_duplicates = _provider_duplicates(provider_calls)
    unexpected = tuple(call for call in actual_calls if call not in expected_calls)
    final_exact = parsed_final == case.expected_final
    calls_exact = (
        Counter(actual_calls) == Counter(expected_calls)
        if case.call_prerequisites
        else actual_calls == expected_calls
    )
    invalid_state_transitions = tuple(scripted_state.invalid_transitions)
    task_exact = calls_exact and not invalid_state_transitions and final_exact
    native_compaction_required = (
        case.requires_native_compaction and transport.name == "native_responses_websocket"
    )
    native_compaction_observed = bool(provider_compactions)
    passed = task_exact and (not native_compaction_required or native_compaction_observed)
    return ContextEvalResult(
        case_id=case.case_id,
        transport=transport.name,
        passed=passed,
        expected_calls=expected_calls,
        actual_calls=actual_calls,
        model_calls=emitted_calls,
        provider_calls=tuple(provider_calls),
        provider_compactions=tuple(provider_compactions),
        provider_duplicate_calls=provider_duplicates,
        coalesced_duplicate_calls=tuple(coalesced_duplicate_calls),
        missing_calls=missing,
        duplicate_calls=duplicates,
        unexpected_calls=unexpected,
        invalid_state_transitions=invalid_state_transitions,
        final_exact=final_exact,
        task_exact=task_exact,
        native_compaction_required=native_compaction_required,
        native_compaction_observed=native_compaction_observed,
        expected_final=case.expected_final,
        actual_final=parsed_final,
        final_text=final_text,
        transcript=tuple(messages),
        turns=tuple(turns),
        elapsed_seconds=time.perf_counter() - started_run,
        outbound_bytes=sum(turn.outbound_bytes for turn in turns),
        usage=_sum_usage(turn.usage for turn in turns),
        used_previous_response_turns=transport.used_previous_response_turns,
        full_context_turns=transport.full_context_turns,
        effective_compact_threshold=transport.effective_compact_threshold,
    )


def _json_bytes(value: Any) -> int:
    return len(json.dumps(value, separators=(",", ":")).encode())


def _missing_occurrences(expected: tuple[str, ...], actual: tuple[str, ...]) -> tuple[str, ...]:
    remaining = Counter(actual)
    missing: list[str] = []
    for call in expected:
        if remaining[call] > 0:
            remaining[call] -= 1
        else:
            missing.append(call)
    return tuple(missing)


def _excess_expected_occurrences(
    expected: tuple[str, ...], actual: tuple[str, ...]
) -> tuple[str, ...]:
    allowance = Counter(expected)
    excess: list[str] = []
    for call in actual:
        if allowance[call] > 0:
            allowance[call] -= 1
        elif call in allowance:
            excess.append(call)
    return tuple(excess)


def _assistant_tool_message(text: str, calls: list[dict[str, str]]) -> dict[str, Any]:
    return {
        "role": "assistant",
        "content": text or None,
        "tool_calls": [
            {
                "id": call["id"],
                "type": "function",
                "function": {"name": call["name"], "arguments": call["arguments"]},
            }
            for call in calls
        ],
    }


def _append_tool_result(
    messages: list[dict[str, Any]],
    tool_call_id: str,
    result: dict[str, Any],
) -> None:
    messages.append(
        {
            "role": "tool",
            "tool_call_id": tool_call_id,
            "content": json.dumps(result, separators=(",", ":")),
        }
    )


async def _consume_stream(
    stream: Any,
) -> tuple[str, list[dict[str, str]], UsageMetric]:
    text = ""
    calls: dict[int, dict[str, str]] = {}
    usage = UsageMetric()
    async for chunk in stream:
        if getattr(chunk, "usage", None) is not None:
            usage = _read_usage(chunk.usage)
        choice = chunk.choices[0] if getattr(chunk, "choices", None) else None
        delta = getattr(choice, "delta", None) if choice is not None else None
        if delta is None:
            continue
        text += getattr(delta, "content", None) or ""
        for tool_call in getattr(delta, "tool_calls", None) or []:
            call = calls.setdefault(int(tool_call.index), {"id": "", "name": "", "arguments": ""})
            call["id"] = getattr(tool_call, "id", None) or call["id"]
            function = getattr(tool_call, "function", None)
            call["name"] = getattr(function, "name", None) or call["name"]
            call["arguments"] += getattr(function, "arguments", None) or ""
    return text, [calls[index] for index in sorted(calls)], usage


def _read_usage(value: Any) -> UsageMetric:
    input_details = getattr(value, "prompt_tokens_details", None)
    output_details = getattr(value, "completion_tokens_details", None)
    return UsageMetric(
        input_tokens=int(getattr(value, "prompt_tokens", 0) or 0),
        cached_input_tokens=int(getattr(input_details, "cached_tokens", 0) or 0),
        output_tokens=int(getattr(value, "completion_tokens", 0) or 0),
        reasoning_output_tokens=int(getattr(output_details, "reasoning_tokens", 0) or 0),
    )


def _sum_usage(values: Any) -> UsageMetric:
    rows = tuple(values)
    return UsageMetric(
        input_tokens=sum(row.input_tokens for row in rows),
        cached_input_tokens=sum(row.cached_input_tokens for row in rows),
        output_tokens=sum(row.output_tokens for row in rows),
        reasoning_output_tokens=sum(row.reasoning_output_tokens for row in rows),
    )


def _parse_final(text: str) -> dict[str, Any] | None:
    stripped = text.strip()
    if stripped.startswith("```json") and stripped.endswith("```"):
        stripped = stripped[7:-3].strip()
    try:
        value = json.loads(stripped)
    except json.JSONDecodeError:
        return None
    return value if isinstance(value, dict) else None
