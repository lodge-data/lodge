"""Unit tests for manifest assembly in :class:`ToolRegistry`.

The rule: core + query are always present; control-tier tools load only
for the conversation's active workspaces.

Tools are configured at *construction* time by ``build_tool_registry``;
the registry does not mutate tools after registration.

These tests exercise the registry directly -- they're the trust-boundary
contract that UI and API code rely on.
"""

from __future__ import annotations

from typing import Any

import pytest

from backend.core.agent.contracts import Tool
from backend.core.agent.loop.model_payload import PageSpec
from backend.core.agent.registry import ConversationContext, ToolRegistry
from backend.core.agent.tool_discovery import DeferredTool, initially_visible_tools

pytestmark = pytest.mark.unit


class _FakeTool(Tool):
    """Minimal Tool stub for registry exercises.

    Declared read-only so the registry's permission ratchet lets it
    register. These tests are about *which* tools land in a manifest,
    not about whether a mutating tool can be approved -- that contract
    has its own suite in ``backend/tests/core/agent``.
    """

    def __init__(self, tool_name: str) -> None:
        self._name = tool_name

    def is_read_only(self) -> bool:
        return True

    def name(self) -> str:
        return self._name

    def schema(self) -> dict:
        return {
            "name": self._name,
            "description": "fake",
            "parameters": {"type": "object", "properties": {}},
        }

    async def execute(self, tool_input: dict) -> Any:
        return {}


class _SchemaNameMismatchTool(_FakeTool):
    def schema(self) -> dict:
        schema = super().schema()
        schema["name"] = "different_name"
        return schema


def _build_registry() -> ToolRegistry:
    reg = ToolRegistry()
    reg.register_core(_FakeTool("search_documents"))
    reg.register_query(_FakeTool("query_ontology"))
    reg.register_query(_FakeTool("build_workspace_asset"))
    reg.register_query(_FakeTool("query_project_sql"))
    reg.register_query(_FakeTool("query_transform_workspace"))
    reg.register_control("network", _FakeTool("control_network_workspace"))
    reg.register_control("network", _FakeTool("network_mapping_control"))
    reg.register_control("document_workspace", _FakeTool("control_document_workspace"))
    reg.register_control("transform", _FakeTool("control_transform_workspace"))
    return reg


class TestManifestByActiveWorkspace:
    def test_query_tier_is_always_present(self):
        reg = _build_registry()
        names = {
            tool.name() for tool in initially_visible_tools(reg.manifest(ConversationContext()))
        }
        assert "search_documents" in names
        assert "query_ontology" in names
        assert "query_transform_workspace" in names
        assert "build_workspace_asset" in names

    def test_control_tools_load_for_active_workspaces(self):
        reg = _build_registry()
        ctx = ConversationContext(active_workspaces=["network"])
        names = {tool.name() for tool in initially_visible_tools(reg.manifest(ctx))}
        assert "control_network_workspace" in names
        # Multiple control tools under the same workspace key all load.
        assert "network_mapping_control" in names
        # An inactive workspace's controls stay out.
        assert "control_transform_workspace" not in names

    def test_every_active_workspace_contributes_its_controls(self):
        reg = _build_registry()
        ctx = ConversationContext(
            active_workspaces=["network", "document_workspace", "transform"],
        )
        names = {tool.name() for tool in initially_visible_tools(reg.manifest(ctx))}
        assert "control_network_workspace" in names
        assert "control_document_workspace" in names
        assert "control_transform_workspace" in names

    def test_no_active_workspaces_means_no_control_tools(self):
        reg = _build_registry()
        names = {
            tool.name() for tool in initially_visible_tools(reg.manifest(ConversationContext()))
        }
        assert not any(n.startswith("control_") for n in names)
        assert "tool_search" in names

    @pytest.mark.asyncio
    async def test_inactive_controls_are_registered_and_searchable(self):
        reg = _build_registry()
        manifest = reg.manifest(ConversationContext())
        deferred_names = {tool.name() for tool in manifest if isinstance(tool, DeferredTool)}
        assert "control_transform_workspace" in deferred_names

        search = next(tool for tool in manifest if tool.name() == "tool_search")
        result = await search.execute({"query": "control transform workspace"})

        assert "control_transform_workspace" in result["loaded_tool_names"]
        assert result["loaded_count"] == len(result["loaded_tool_names"])
        assert "now callable" in result["message"]

    def test_request_routing_exposes_relevant_queries_and_defers_the_rest(self):
        reg = _build_registry()
        manifest = reg.manifest(ConversationContext(request_text="query ontology entities"))
        visible = {tool.name() for tool in initially_visible_tools(manifest)}
        deferred = {tool.name() for tool in manifest if isinstance(tool, DeferredTool)}

        assert "query_ontology" in visible
        assert "query_transform_workspace" in deferred
        assert "build_workspace_asset" in deferred
        assert "tool_search" in visible


class TestToolContractValidation:
    def test_rejects_non_tool_instances(self):
        reg = ToolRegistry()
        with pytest.raises(TypeError, match="must subclass"):
            reg.register_query(object())  # type: ignore[arg-type]

    def test_rejects_schema_name_mismatch(self):
        reg = ToolRegistry()
        with pytest.raises(ValueError, match="schema name"):
            reg.register_query(_SchemaNameMismatchTool("query_mismatch"))

    def test_rejects_duplicate_tool_names(self):
        reg = ToolRegistry()
        reg.register_query(_FakeTool("query_duplicate"))
        with pytest.raises(ValueError, match="Duplicate agent tool name"):
            reg.register_control("network", _FakeTool("query_duplicate"))


class TestRegistryHasNoLegacyDenylist:
    def test_manifest_does_not_filter_arbitrary_tool_names(self):
        reg = _build_registry()
        names = {tool.name() for tool in reg.manifest(ConversationContext())}
        assert "query_project_sql" in names


class TestRegistryDoesNotMutateTools:
    def test_manifest_does_not_call_setters_on_tools(self):
        """Construction-time injection is the only configuration path.

        A tool that exposes a mode setter (legacy shape) must NOT be
        invoked by the registry -- otherwise we'd silently re-introduce
        the dual-config footgun the cleanup removed.
        """

        class _SpyTool(_FakeTool):
            def __init__(self, tool_name: str) -> None:
                super().__init__(tool_name)
                self.setter_calls: list[bool] = []

            def set_mode(self, value: bool) -> None:
                self.setter_calls.append(value)

        reg = ToolRegistry()
        spy = _SpyTool("query_with_legacy_setter")
        reg.register_query(spy)
        reg.manifest(ConversationContext())
        reg.manifest(ConversationContext(active_workspaces=["network"]))
        assert spy.setter_calls == []


class TestConversationContextDefaults:
    def test_defaults_to_no_active_workspaces(self):
        ctx = ConversationContext()
        assert ctx.active_workspaces == []
        assert ctx.request_text is None


class _PagedTool(_FakeTool):
    """A tool whose declared page handle matches its own schema."""

    def schema(self) -> dict:
        schema = super().schema()
        schema["parameters"]["properties"] = {
            "offset": {"type": "integer"},
            "limit": {"type": "integer"},
            "kinds": {"type": "array", "items": {"type": "string"}},
        }
        return schema

    def paged_collections(self) -> dict[str, PageSpec]:
        return {"rows": PageSpec(path="rows", carry_params=("kinds",))}


class _UnhonourablePagingTool(_PagedTool):
    def paged_collections(self) -> dict[str, PageSpec]:
        return {"rows": PageSpec(path="rows", offset_param="cursor")}


class _UnknownCarryParamTool(_PagedTool):
    def paged_collections(self) -> dict[str, PageSpec]:
        return {"rows": PageSpec(path="rows", carry_params=("nonexistent_filter",))}


class TestPagingContract:
    """A declared page handle must be a call the tool would actually accept.

    When the loop shortens a result it hands the agent this call verbatim. A
    handle naming parameters the tool rejects is worse than admitting the
    remainder is unreachable: the agent burns turns on it and concludes the
    data is broken rather than the declaration.
    """

    def test_a_matching_declaration_registers(self):
        ToolRegistry().register_query(_PagedTool("paged_tool"))

    def test_an_offset_param_the_schema_rejects_is_refused(self):
        with pytest.raises(ValueError, match="which its schema does not accept"):
            ToolRegistry().register_query(_UnhonourablePagingTool("bad_paged_tool"))

    def test_a_carry_param_the_schema_rejects_is_refused(self):
        with pytest.raises(ValueError, match="carry_params"):
            ToolRegistry().register_query(_UnknownCarryParamTool("bad_carry_tool"))

    def test_declaring_nothing_is_allowed(self):
        # Correct for a tool returning one scalar or a fixed-size struct. A
        # tool that returns a growing list and declares nothing is caught at
        # runtime instead, where the shortened collection is observable.
        ToolRegistry().register_query(_FakeTool("undeclared_tool"))
