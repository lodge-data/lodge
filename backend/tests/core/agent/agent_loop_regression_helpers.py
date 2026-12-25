# ruff: noqa: F401,I001

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any

import pytest

from backend.core.agent._source_refs import SOURCE_REFS_UNAVAILABLE_KEY
from backend.core.agent.loop import AgentLoop
from backend.core.agent.provenance import provenance_marker
from backend.core.agent import permissions
from backend.core.agent.permissions import ToolPreview
from backend.core.agent.contracts import Tool


class RecordingTool(Tool):
    def __init__(self, name: str = "record_qda_step") -> None:
        self._name = name
        self.calls: list[dict[str, Any]] = []

    def name(self) -> str:
        return self._name

    def schema(self) -> dict:
        return {
            "name": self.name(),
            "description": "Records an operational execution-loop step.",
            "parameters": {"type": "object", "properties": {"step": {"type": "integer"}}},
        }

    async def execute(self, tool_input: dict) -> Any:
        self.calls.append(tool_input)
        return {"recorded": tool_input}

    def is_read_only(self) -> bool:
        # Test double with no durable effect. Without this the permission
        # rail correctly refuses it as an unclassified mutation.
        return True


class InMemoryUpdateGoalTool(Tool):
    def __init__(self) -> None:
        self.statuses: list[str] = []

    def name(self) -> str:
        return "update_goal"

    def schema(self) -> dict:
        return {
            "name": self.name(),
            "description": "Marks a test goal complete or blocked.",
            "parameters": {"type": "object", "properties": {"status": {"type": "string"}}},
        }

    async def execute(self, tool_input: dict) -> Any:
        status = str(tool_input.get("status") or "")
        self.statuses.append(status)
        goal_status = "completion_pending" if status == "complete" else status
        return {
            "goal": {
                "id": "00000000-0000-4000-8000-000000000001",
                "objective": "test",
                "status": goal_status,
            }
        }

    def mutation_kind(self, tool_input: dict[str, Any]) -> str:
        return permissions.SESSION

    def preview(self, tool_input: dict[str, Any]) -> None:
        return None


class InMemoryUpdatePlanTool(Tool):
    def name(self) -> str:
        return "update_plan"

    def schema(self) -> dict:
        return {
            "name": self.name(),
            "description": "Updates a test checklist.",
            "parameters": {"type": "object", "properties": {"plan": {"type": "array"}}},
        }

    async def execute(self, tool_input: dict) -> Any:
        return {"plan": {"plan": tool_input["plan"], "updated_at": "2026-06-02T00:00:00+00:00"}}

    def mutation_kind(self, tool_input: dict[str, Any]) -> str:
        return permissions.SESSION

    def preview(self, tool_input: dict[str, Any]) -> None:
        return None


class _SourceRefRequiredTool(Tool):
    """Base for the citation-contract doubles: they differ only in payload."""

    payload: dict[str, Any] = {}

    def name(self) -> str:
        return "query_ontology"

    def schema(self) -> dict:
        return {
            "name": self.name(),
            "description": "Returns ontology evidence.",
            "parameters": {"type": "object", "properties": {}},
        }

    def requires_source_refs(self) -> bool:
        return True

    async def execute(self, tool_input: dict) -> Any:
        return dict(self.payload)

    def is_read_only(self) -> bool:
        # Test double with no durable effect. Without this the permission
        # rail correctly refuses it as an unclassified mutation.
        return True


class UncitedEvidenceTool(_SourceRefRequiredTool):
    payload = {"entities": [{"name": "Ada Lovelace", "type": "person"}], "total": 1}


class DeclaredUncitableTool(_SourceRefRequiredTool):
    """Returns real rows and declares that none of them name an asset.

    An aggregate over the ontology relations is the real case: it produces
    findings but selects no id, so there is nothing honest to cite.
    """

    payload = {"rows": [{"entity_type": "person", "n": 2}], "source_refs": []}

    def uncitable_reason(self, result: Any) -> str | None:
        return "These rows carry no id column."


class EmptyCitedTool(_SourceRefRequiredTool):
    payload = {"entities": [], "total": 0}


class SummaryOverrideTool(Tool):
    def name(self) -> str:
        return "query_project_sql"

    def schema(self) -> dict:
        return {
            "name": self.name(),
            "description": "Returns a compact LLM summary and a larger UI payload.",
            "parameters": {"type": "object", "properties": {}},
        }

    async def execute(self, tool_input: dict) -> Any:
        return {
            "rows": [{"name": "Ada"}, {"name": "Grace"}],
            "_llm_summary": "Two named rows returned.",
            "_internal_trace": "not for UI",
        }

    def is_read_only(self) -> bool:
        # Test double with no durable effect. Without this the permission
        # rail correctly refuses it as an unclassified mutation.
        return True


class ReturningErrorTool(Tool):
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def name(self) -> str:
        return "query_project_sql"

    def schema(self) -> dict:
        return {
            "name": self.name(),
            "description": "Runs a SQL query.",
            "parameters": {"type": "object", "properties": {"sql": {"type": "string"}}},
        }

    async def execute(self, tool_input: dict) -> Any:
        self.calls.append(tool_input)
        return {"error": "Query must reference at least one project data table."}

    def is_read_only(self) -> bool:
        # Test double with no durable effect. Without this the permission
        # rail correctly refuses it as an unclassified mutation.
        return True


class ReturningParserErrorTool(Tool):
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def name(self) -> str:
        return "query_project_sql"

    def schema(self) -> dict:
        return {
            "name": self.name(),
            "description": "Runs a SQL query.",
            "parameters": {"type": "object", "properties": {"sql": {"type": "string"}}},
        }

    async def execute(self, tool_input: dict) -> Any:
        self.calls.append(tool_input)
        return {"error": "Query failed: Query failed: ParserException"}

    def is_read_only(self) -> bool:
        # Test double with no durable effect. Without this the permission
        # rail correctly refuses it as an unclassified mutation.
        return True


class ReturningDatetimeTool(Tool):
    def name(self) -> str:
        return "query_project_sql"

    def schema(self) -> dict:
        return {
            "name": self.name(),
            "description": "Runs a SQL query.",
            "parameters": {"type": "object", "properties": {"sql": {"type": "string"}}},
        }

    async def execute(self, tool_input: dict) -> Any:
        return {"rows": [{"created_at": datetime(2026, 5, 29, tzinfo=timezone.utc)}]}

    def is_read_only(self) -> bool:
        # Test double with no durable effect. Without this the permission
        # rail correctly refuses it as an unclassified mutation.
        return True


class ContractMutationTool(Tool):
    def __init__(self, *, emit_marker: bool) -> None:
        self.emit_marker = emit_marker
        self.seen_context = None

    def name(self) -> str:
        return "control_document_workspace"

    def schema(self) -> dict:
        return {
            "name": self.name(),
            "description": "Mutates a document workspace.",
            "parameters": {"type": "object", "properties": {"action": {"type": "string"}}},
        }

    def mutation_kind(self, tool_input: dict[str, Any]) -> str:
        return "content_write"

    async def execute(self, tool_input: dict) -> Any:
        self.seen_context = self._invocation_context
        result = {"ok": True}
        return provenance_marker(result, records=1) if self.emit_marker else result

    def preview(self, tool_input: dict[str, Any]) -> ToolPreview:
        return ToolPreview(
            summary=f"{tool_input.get('action', 'modify')} a document workspace",
            subject="document_workspace:test",
            details=list(tool_input.items()),
        )


class RaisingTool(Tool):
    def name(self) -> str:
        return "query_project_sql"

    def schema(self) -> dict:
        return {
            "name": self.name(),
            "description": "Runs a SQL query.",
            "parameters": {"type": "object", "properties": {"sql": {"type": "string"}}},
        }

    async def execute(self, tool_input: dict) -> Any:
        raise RuntimeError("database connection failed")

    def is_read_only(self) -> bool:
        # Test double with no durable effect. Without this the permission
        # rail correctly refuses it as an unclassified mutation.
        return True


class FakeStream:
    def __init__(self, chunks: list[Any]) -> None:
        self._chunks = chunks

    def __aiter__(self):
        return self

    async def __anext__(self):
        if not self._chunks:
            raise StopAsyncIteration
        return self._chunks.pop(0)


class FakeCompletions:
    def __init__(self, streams: list[list[Any] | Exception]) -> None:
        self._streams = streams
        self.messages_seen: list[list[dict[str, Any]]] = []
        self.tools_seen: list[list[dict[str, Any]]] = []

    async def create(self, **kwargs):
        self.messages_seen.append(list(kwargs["messages"]))
        self.tools_seen.append(list(kwargs.get("tools") or []))
        stream = self._streams.pop(0)
        if isinstance(stream, Exception):
            raise stream
        return FakeStream(stream)


class FakeClient:
    def __init__(self, streams: list[list[Any] | Exception]) -> None:
        self.completions = FakeCompletions(streams)
        self.chat = SimpleNamespace(completions=self.completions)


def _chunk(
    *,
    text: str | None = None,
    tool_call: Any | None = None,
    finish_reason: str | None = None,
):
    # ``finish_reason`` is left off the namespace entirely unless asked for, so
    # the default chunk keeps covering providers that never send the field.
    choice = SimpleNamespace(
        delta=SimpleNamespace(
            content=text,
            tool_calls=[tool_call] if tool_call is not None else None,
        )
    )
    if finish_reason is not None:
        choice.finish_reason = finish_reason
    return SimpleNamespace(usage=None, choices=[choice])


def _tool_call(
    call_id: str,
    name: str,
    arguments: str,
    *,
    extra_content: dict[str, Any] | None = None,
    function_extra_content: dict[str, Any] | None = None,
    model_extra: dict[str, Any] | None = None,
):
    return SimpleNamespace(
        index=0,
        id=call_id,
        extra_content=extra_content,
        model_extra=model_extra,
        function=SimpleNamespace(
            name=name,
            arguments=arguments,
            extra_content=function_extra_content,
        ),
    )


def final_text_from_events(events: list[Any]) -> str:
    """Join the validated turn text carried by ``text_final`` events."""
    return "".join(
        str(event.data.get("text") or "") for event in events if event.type == "text_final"
    )


def delta_text_from_events(events: list[Any]) -> str:
    """Join the raw streamed text carried by ``text_delta`` events."""
    return "".join(
        str(event.data.get("text") or "") for event in events if event.type == "text_delta"
    )


__all__ = [name for name in globals() if not name.startswith("__")]
