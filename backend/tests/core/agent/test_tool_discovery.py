from __future__ import annotations

from typing import Any

import pytest

from backend.core.agent.contracts import Tool
from backend.core.agent.loop import AgentLoop
from backend.core.agent.loop.model_payload import PageSpec
from backend.core.agent.tool_discovery import (
    DeferredTool,
    ToolSearchTool,
    initially_visible_tools,
    load_deferred_tool_schemas,
)
from backend.core.llm.providers import PROVIDERS

pytestmark = pytest.mark.unit


class _Tool(Tool):
    def __init__(self, name: str, description: str) -> None:
        self._name = name
        self._description = description

    def name(self) -> str:
        return self._name

    def schema(self) -> dict:
        return {
            "name": self._name,
            "description": self._description,
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "description": "retire purge materialize table mappings",
                    }
                },
            },
        }

    async def execute(self, tool_input: dict) -> Any:
        return {"ok": True}

    def is_read_only(self) -> bool:
        return True


class _ContractTool(_Tool):
    def history_token_budget(self) -> int | None:
        return 12_345

    def paged_collections(self) -> dict[str, PageSpec]:
        return {
            "rows": PageSpec(
                path="rows",
                offset_param="offset",
                limit_param="limit",
                carry_params=("query",),
            )
        }

    def uncitable_reason(self, result: Any) -> str | None:
        return "aggregate has no addressable source" if result == {"aggregate": True} else None


@pytest.mark.asyncio
async def test_tool_search_loads_real_deferred_schema_for_next_model_call() -> None:
    direct = _Tool("query_ontology_workspace", "Read ontology state")
    deferred = DeferredTool(
        _Tool(
            "control_ontology_workspace",
            "Build and clean ontology mappings",
        ),
        source="ontology",
    )
    search = ToolSearchTool([deferred])
    tools = [direct, search, deferred]
    loop = AgentLoop(
        api_key="test",
        model="test-model",
        tools=tools,
        system_prompt="test",
    )

    initial_names = {schema["function"]["name"] for schema in loop._tool_schemas}
    assert initial_names == {"query_ontology_workspace", "tool_search"}
    assert {tool.name() for tool in initially_visible_tools(tools)} == initial_names

    result = await search.execute({"query": "purge and rematerialize ontology table mapping"})
    loaded = load_deferred_tool_schemas(
        result,
        tools=loop._tools,
        deferred_names=loop._deferred_tool_names,
        loaded_names=loop._loaded_deferred_tool_names,
        schemas=loop._tool_schemas,
    )

    assert loaded == ["control_ontology_workspace"]
    final_names = {schema["function"]["name"] for schema in loop._tool_schemas}
    assert final_names == {
        "query_ontology_workspace",
        "tool_search",
        "control_ontology_workspace",
    }
    assert (
        load_deferred_tool_schemas(
            result,
            tools=loop._tools,
            deferred_names=loop._deferred_tool_names,
            loaded_names=loop._loaded_deferred_tool_names,
            schemas=loop._tool_schemas,
        )
        == []
    )


@pytest.mark.asyncio
async def test_tool_search_pages_every_match_without_shortening_or_duplicates() -> None:
    deferred = [
        DeferredTool(
            _Tool(f"ontology_tool_{index:02d}", "Inspect ontology relationships"),
            source="ontology",
        )
        for index in range(19)
    ]
    search = ToolSearchTool(deferred)
    seen: list[str] = []
    offset = 0

    while True:
        result = await search.execute(
            {
                "query": "inspect ontology relationships",
                "limit": 15,
                "offset": offset,
            }
        )
        assert len(result["loaded_tool_names"]) <= 8
        assert result["loaded_count"] == len(result["loaded_tool_names"])
        assert "now callable" in result["message"]
        seen.extend(result["loaded_tool_names"])
        if not result["has_more"]:
            assert result["next_offset"] is None
            break
        assert result["next_offset"] > offset
        offset = result["next_offset"]

    assert len(seen) == 19
    assert len(set(seen)) == 19
    assert set(seen) == {tool.name() for tool in deferred}
    assert set(search.paged_collections()) == {"loaded_tool_names"}


@pytest.mark.asyncio
async def test_tools_asked_for_by_name_all_load_however_large_they_are() -> None:
    names = [f"large_{index}" for index in range(4)]
    search = ToolSearchTool([DeferredTool(_Tool(n, "x" * 30_000), source="s") for n in names])

    result = await search.execute({"query": f"select:{','.join(names)}"})

    assert result["loaded_tool_names"] == names
    assert result["has_more"] is False


def test_deferred_tool_preserves_the_real_tools_result_contracts() -> None:
    deferred = DeferredTool(
        _ContractTool("query_records", "Query complete records"),
        source="ontology",
    )

    assert deferred.history_token_budget() == 12_345
    assert set(deferred.paged_collections()) == {"rows"}
    assert deferred.uncitable_reason({"aggregate": True}) == ("aggregate has no addressable source")


@pytest.mark.parametrize("provider_name", sorted(PROVIDERS))
def test_every_supported_provider_receives_the_same_complete_discovery_contract(
    provider_name: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    if provider_name == "chatgpt_codex":
        monkeypatch.setattr(
            "backend.core.llm.chatgpt_codex.make_chatgpt_codex_async_client",
            lambda: object(),
        )
    direct = _Tool("query_ontology_workspace", "Read ontology state")
    deferred = DeferredTool(
        _ContractTool("control_ontology_workspace", "Build ontology relationships"),
        source="ontology",
    )
    search = ToolSearchTool([deferred])

    loop = AgentLoop(
        api_key="" if provider_name == "chatgpt_codex" else "test",
        model="test-model",
        provider=provider_name,
        client_type=PROVIDERS[provider_name].client_type,
        tools=[direct, search, deferred],
        system_prompt="test",
    )

    assert {schema["function"]["name"] for schema in loop._tool_schemas} == {
        "query_ontology_workspace",
        "tool_search",
    }
    assert loop._tools["control_ontology_workspace"].schema() == deferred.schema()
    assert loop._tools["control_ontology_workspace"].history_token_budget() == 12_345
    assert set(loop._tools["control_ontology_workspace"].paged_collections()) == {"rows"}


async def test_tool_search_says_when_a_data_access_rule_removed_tools() -> None:
    tools = [DeferredTool(_Tool("query_ontology", "Read records"), source="ontology")]

    limited = await ToolSearchTool(tools, limited_by_data_access=True).execute(
        {"query": "zzz unknown"}
    )
    open_access = await ToolSearchTool(tools).execute({"query": "zzz unknown"})

    assert "data access rule" in limited["message"]
    assert "role is not the cause" in limited["message"]
    assert "data access rule" not in open_access["message"]
