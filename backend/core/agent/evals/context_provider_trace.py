"""Complete provider-side evidence captured during context benchmarks."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from backend.core.llm.responses_event_trace import ResponsesEventTrace

if TYPE_CHECKING:
    from backend.core.agent.evals.context_benchmark import NativeResponsesTransport


class ProviderTrace:
    """Reconstruct calls and retain compaction items without modifying them."""

    def __init__(self) -> None:
        self._trace = ResponsesEventTrace()

    def reset(self) -> None:
        self._trace = ResponsesEventTrace()

    def observe(self, raw: Any) -> None:
        try:
            event = json.loads(raw)
        except (TypeError, ValueError):
            return
        if not isinstance(event, dict):
            return
        self._trace.observe(event)

    def calls(self) -> tuple[dict[str, Any], ...]:
        return self._trace.calls()

    def compactions(self) -> tuple[dict[str, Any], ...]:
        return self._trace.compactions()


def provider_duplicates(calls: list[dict[str, Any]]) -> tuple[dict[str, Any], ...]:
    grouped: dict[tuple[int, str, str], list[dict[str, Any]]] = {}
    for call in calls:
        signature = (
            int(call.get("turn") or 0),
            str(call.get("name") or ""),
            str(call.get("arguments") or ""),
        )
        grouped.setdefault(signature, []).append(call)
    return tuple(
        {
            "turn": turn,
            "name": name,
            "arguments": arguments,
            "call_ids": [str(row.get("call_id") or "") for row in rows],
        }
        for (turn, name, arguments), rows in grouped.items()
        if len(rows) > 1
    )


class MeteredSocket:
    def __init__(self, socket: Any, owner: "NativeResponsesTransport") -> None:
        self._socket = socket
        self._owner = owner

    async def send(self, data: Any) -> Any:
        self._owner.last_outbound_bytes += len(
            data.encode("utf-8") if isinstance(data, str) else bytes(data)
        )
        payload = json.loads(data)
        if payload.get("previous_response_id"):
            self._owner.used_previous_response_turns += 1
        else:
            self._owner.full_context_turns += 1
        return await self._socket.send(data)

    async def recv(self) -> Any:
        data = await self._socket.recv()
        self._owner.observe_provider_event(data)
        return data

    async def __aiter__(self) -> Any:
        async for data in self._socket:
            self._owner.observe_provider_event(data)
            yield data

    async def close(self) -> Any:
        return await self._socket.close()
