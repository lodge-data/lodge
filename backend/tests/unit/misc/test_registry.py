"""Unit tests for the ToolRegistry."""

from __future__ import annotations

from typing import Any

import pytest

from backend.core.agent.contracts import Tool
from backend.core.agent.registry import ConversationContext, ToolRegistry
from backend.core.agent.tool_discovery import DeferredTool, initially_visible_tools

pytestmark = pytest.mark.unit


# -- Fake tools for testing ----------------------------------------------------


class _FakeTool(Tool):
    """Minimal Tool implementation for registry tests.

    Declared read-only so the registry's permission ratchet lets it
    register; these tests are about manifest assembly, not approval.
    """

    def __init__(self, tool_name: str, description: str = "fake") -> None:
        self._name = tool_name
        self._description = description

    def is_read_only(self) -> bool:
        return True

    def name(self) -> str:
        return self._name

    def schema(self) -> dict:
        return {
            "name": self._name,
            "description": self._description,
            "parameters": {"type": "object", "properties": {}},
        }

    async def execute(self, tool_input: dict) -> Any:
        return {}


def _build_registry() -> ToolRegistry:
    """Pre-populated registry with one tool per category."""
    reg = ToolRegistry()
    reg.register_core(_FakeTool("search_documents"))
    reg.register_core(_FakeTool("list_documents"))
    reg.register_query(_FakeTool("query_ontology"))
    reg.register_control("network", _FakeTool("control_network_workspace"))
    reg.register_control("network", _FakeTool("query_network_workspace"))
    reg.register_control("transform", _FakeTool("control_transform_workspace"))
    return reg


# -- Tests ---------------------------------------------------------------------


class TestManifestCoreAndQuery:
    def test_always_includes_core_tools(self):
        reg = _build_registry()
        tools = reg.manifest(ConversationContext())
        names = [t.name() for t in tools]
        assert "search_documents" in names
        assert "list_documents" in names

    def test_always_includes_query_tools(self):
        reg = _build_registry()
        tools = reg.manifest(ConversationContext())
        names = [t.name() for t in tools]
        assert "query_ontology" in names

    def test_empty_workspaces_still_returns_core_and_query(self):
        reg = _build_registry()
        tools = initially_visible_tools(
            reg.manifest(ConversationContext(active_workspaces=[]))
        )
        names = [t.name() for t in tools]
        assert "search_documents" in names
        assert "query_ontology" in names
        assert "control_network_workspace" not in names

    @pytest.mark.parametrize(
        "tool_name",
        ["correct_ontology_records", "materialize_ontology_records"],
    )
    def test_ontology_write_queries_are_always_offered(self, tool_name: str):
        reg = _build_registry()
        reg.register_query(_FakeTool(tool_name))

        names = {tool.name() for tool in reg.manifest(ConversationContext())}

        assert tool_name in names

    def test_request_routing_keeps_all_tools_dispatchable(self):
        reg = _build_registry()
        manifest = reg.manifest(
            ConversationContext(request_text="query ontology relationships")
        )

        assert {tool.name() for tool in manifest} == {
            tool.name() for tool in reg.manifest(ConversationContext())
        } | {"tool_search"}
        visible = {tool.name() for tool in initially_visible_tools(manifest)}
        assert "query_ontology" in visible
        assert "control_network_workspace" not in visible

    @pytest.mark.asyncio
    async def test_request_routing_defers_unrelated_tools_without_removing_them(self):
        reg = _build_registry()
        manifest = reg.manifest(
            ConversationContext(request_text="query ontology relationships")
        )
        deferred = {
            tool.name() for tool in manifest if isinstance(tool, DeferredTool)
        }
        assert "list_documents" in deferred

        search = next(tool for tool in manifest if tool.name() == "tool_search")
        result = await search.execute({"query": "list documents"})
        assert "list_documents" in result["loaded_tool_names"]

    def test_request_routing_bounds_complete_schema_payloads_without_truncation(self):
        reg = ToolRegistry()
        reg.register_query(_FakeTool("alpha_ontology", "ontology " + "a" * 30_000))
        reg.register_query(_FakeTool("beta_ontology", "ontology " + "b" * 30_000))
        reg.register_query(_FakeTool("small_ontology", "ontology relationships"))

        manifest = reg.manifest(ConversationContext(request_text="ontology relationships"))
        visible = initially_visible_tools(manifest)
        visible_names = {tool.name() for tool in visible}
        schemas_by_name = {tool.name(): tool.schema() for tool in manifest}

        assert len({"alpha_ontology", "beta_ontology"} & visible_names) == 1
        assert "small_ontology" in visible_names
        assert schemas_by_name["alpha_ontology"]["description"].endswith("a" * 30_000)
        assert schemas_by_name["beta_ontology"]["description"].endswith("b" * 30_000)


class TestManifestControlTools:
    """Control-tier tools load only for active workspaces.

    See :mod:`backend.tests.contracts.agent.test_tool_registry_contract`
    for the trust-boundary version of this contract.
    """

    def test_network_workspace_includes_control_tools(self):
        reg = _build_registry()
        tools = reg.manifest(ConversationContext(active_workspaces=["network"]))
        names = [t.name() for t in tools]
        assert "control_network_workspace" in names
        assert "query_network_workspace" in names

    def test_transform_workspace_includes_control_tool(self):
        reg = _build_registry()
        tools = initially_visible_tools(
            reg.manifest(ConversationContext(active_workspaces=["transform"]))
        )
        names = [t.name() for t in tools]
        assert "control_transform_workspace" in names
        assert "control_network_workspace" not in names

    def test_multiple_workspaces(self):
        reg = _build_registry()
        tools = reg.manifest(
            ConversationContext(
                active_workspaces=["network", "transform"],
            )
        )
        names = [t.name() for t in tools]
        assert "control_network_workspace" in names
        assert "control_transform_workspace" in names

    def test_unknown_workspace_adds_nothing(self):
        reg = _build_registry()
        base = reg.manifest(ConversationContext())
        with_unknown = reg.manifest(
            ConversationContext(
                active_workspaces=["nonexistent"],
            )
        )
        assert len(base) == len(with_unknown)


class TestRegistryProperties:
    def test_core_tools_property(self):
        reg = _build_registry()
        assert len(reg.core_tools) == 2

    def test_query_tools_property(self):
        reg = _build_registry()
        assert len(reg.query_tools) == 1

    def test_control_tools_property(self):
        reg = _build_registry()
        assert "network" in reg.control_tools
        assert "transform" in reg.control_tools
        assert len(reg.control_tools["network"]) == 2
        assert len(reg.control_tools["transform"]) == 1
