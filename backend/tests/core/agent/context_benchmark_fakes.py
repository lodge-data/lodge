"""Deterministic transport helpers for context benchmark tests."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any


class Stream:
    def __init__(self, chunks: list[Any]) -> None:
        self._chunks = chunks

    def __aiter__(self) -> "Stream":
        self._index = 0
        return self

    async def __anext__(self) -> Any:
        if self._index >= len(self._chunks):
            raise StopAsyncIteration
        chunk = self._chunks[self._index]
        self._index += 1
        return chunk


class ExactTransport:
    name = "deterministic"
    last_outbound_bytes = 100
    used_previous_response_turns = 0
    full_context_turns = 0
    effective_compact_threshold = None

    def __init__(
        self,
        expected_calls: tuple[str, ...],
        expected_final: dict[str, Any],
        *,
        tool_name: str = "fetch_record",
        argument_name: str = "record_id",
    ) -> None:
        self._expected_calls = expected_calls
        self._expected_final = expected_final
        self._tool_name = tool_name
        self._argument_name = argument_name
        self._turn = 0

    async def create_stream(self, **_kwargs: Any) -> Stream:
        self.full_context_turns += 1
        usage = usage_chunk()
        if self._turn == len(self._expected_calls):
            self._turn += 1
            return Stream([text_chunk(json.dumps(self._expected_final)), usage])
        argument = self._expected_calls[self._turn]
        self._turn += 1
        return Stream(
            [
                tool_chunk(
                    self._turn,
                    argument,
                    tool_name=self._tool_name,
                    argument_name=self._argument_name,
                ),
                usage,
            ]
        )

    async def close(self) -> None:
        return None

    def completed_provider_calls(self) -> tuple[dict[str, str], ...]:
        return ()

    def completed_provider_compactions(self) -> tuple[dict[str, str], ...]:
        return ()


class FirstCallDuplicatingTransport(ExactTransport):
    async def create_stream(self, **kwargs: Any) -> Stream:
        if self._turn != 0:
            return await super().create_stream(**kwargs)
        self.full_context_turns += 1
        argument = self._expected_calls[self._turn]
        self._turn += 1
        first = tool_call(0, "call-1", argument)
        duplicate = tool_call(1, "call-2", argument)
        return Stream([tool_calls_chunk([first, duplicate]), usage_chunk()])


class CompactingNativeTransport(ExactTransport):
    name = "native_responses_websocket"

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._compaction_reported = False

    def completed_provider_compactions(self) -> tuple[dict[str, str], ...]:
        if self._compaction_reported:
            return ()
        self._compaction_reported = True
        return ({"type": "compaction", "encrypted_content": "opaque"},)


def tool_call(
    index: int,
    call_id: str,
    argument: str,
    *,
    tool_name: str = "fetch_record",
    argument_name: str = "record_id",
) -> Any:
    return SimpleNamespace(
        index=index,
        id=call_id,
        function=SimpleNamespace(
            name=tool_name,
            arguments=json.dumps({argument_name: argument}),
        ),
    )


def tool_calls_chunk(calls: list[Any]) -> Any:
    return SimpleNamespace(
        choices=[SimpleNamespace(delta=SimpleNamespace(content=None, tool_calls=calls))],
        usage=None,
    )


def tool_chunk(
    index: int,
    argument: str,
    *,
    tool_name: str = "fetch_record",
    argument_name: str = "record_id",
) -> Any:
    return tool_calls_chunk(
        [
            tool_call(
                0,
                f"call-{index}",
                argument,
                tool_name=tool_name,
                argument_name=argument_name,
            )
        ]
    )


def text_chunk(text: str) -> Any:
    return SimpleNamespace(
        choices=[SimpleNamespace(delta=SimpleNamespace(content=text, tool_calls=None))],
        usage=None,
    )


def usage_chunk() -> Any:
    return SimpleNamespace(
        choices=[],
        usage=SimpleNamespace(
            prompt_tokens=10,
            completion_tokens=2,
            prompt_tokens_details=SimpleNamespace(cached_tokens=3),
            completion_tokens_details=SimpleNamespace(reasoning_tokens=1),
        ),
    )
