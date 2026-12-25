"""Accumulate canonical function calls and compaction items from Responses events."""

from __future__ import annotations

from typing import Any


class ResponsesEventTrace:
    def __init__(self) -> None:
        self._calls: dict[int, dict[str, Any]] = {}
        self._compactions: list[dict[str, Any]] = []

    def observe(self, event: dict[str, Any]) -> None:
        event_type = event.get("type")
        index = int(event.get("output_index") or 0)
        if event_type == "response.output_item.added":
            item = event.get("item")
            if isinstance(item, dict) and item.get("type") == "function_call":
                self._calls[index] = {
                    "output_index": index,
                    "call_id": str(item.get("call_id") or ""),
                    "name": str(item.get("name") or ""),
                    "arguments": str(item.get("arguments") or ""),
                }
            self._record_compactions([item])
        elif event_type == "response.function_call_arguments.delta":
            call = self._calls.get(index)
            if call is not None and isinstance(event.get("delta"), str):
                call["arguments"] += event["delta"]
        elif event_type == "response.function_call_arguments.done":
            call = self._calls.get(index)
            if call is not None and isinstance(event.get("arguments"), str):
                call["arguments"] = event["arguments"]
        elif event_type in {"response.completed", "response.done"}:
            response = event.get("response")
            output = response.get("output") if isinstance(response, dict) else None
            if isinstance(output, list):
                self._record_compactions(output)

    def _record_compactions(self, items: list[Any]) -> None:
        for item in items:
            if not isinstance(item, dict) or item.get("type") not in {
                "compaction",
                "compaction_summary",
            }:
                continue
            if item not in self._compactions:
                self._compactions.append(item)

    def calls(self) -> tuple[dict[str, Any], ...]:
        return tuple(dict(self._calls[index]) for index in sorted(self._calls))

    def compactions(self) -> tuple[dict[str, Any], ...]:
        return tuple(dict(item) for item in self._compactions)
