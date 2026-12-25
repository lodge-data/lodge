from __future__ import annotations

from typing import Any

import pytest

from backend.core.agent.capability_catalog import CapabilityCatalog
from backend.core.agent.contracts import Tool

pytestmark = pytest.mark.unit


class _Tool(Tool):
    def __init__(self, name: str, *, read_only: bool = True) -> None:
        self._name = name
        self._read_only = read_only

    def name(self) -> str:
        return self._name

    def schema(self) -> dict:
        return {
            "name": self._name,
            "description": "shared capability",
            "parameters": {"type": "object", "properties": {}},
        }

    async def execute(self, tool_input: dict) -> Any:
        return tool_input

    def is_read_only(self) -> bool:
        return self._read_only


def test_catalog_returns_isolated_schemas_and_resolves_real_tool() -> None:
    tool = _Tool("query_shared")
    catalog = CapabilityCatalog([tool])

    schema = catalog.describe("query_shared")
    schema["description"] = "changed"

    assert catalog.describe("query_shared")["description"] == "shared capability"
    assert catalog.resolve("query_shared") is tool
    assert catalog.summaries() == [
        {
            "name": "query_shared",
            "description": "shared capability",
            "read_only": True,
        }
    ]


def test_app_catalog_rejects_implicit_or_mutating_tools() -> None:
    with pytest.raises(ValueError, match="not exposed"):
        CapabilityCatalog(
            [_Tool("query_hidden")],
            app_workspace_allowlist=frozenset({"query_shared"}),
        )
    with pytest.raises(ValueError, match="must be read-only"):
        CapabilityCatalog(
            [_Tool("control_unsafe", read_only=False)],
            app_workspace_allowlist=frozenset({"control_unsafe"}),
        )


def test_app_catalog_requires_explicit_mutation_allowlist() -> None:
    tool = _Tool("infer_model", read_only=False)
    catalog = CapabilityCatalog(
        [tool],
        app_workspace_allowlist=frozenset({"infer_model"}),
        app_workspace_mutation_allowlist=frozenset({"infer_model"}),
    )

    assert catalog.resolve("infer_model") is tool
    assert catalog.summaries()[0]["read_only"] is False


def test_catalog_rejects_duplicate_capability_names() -> None:
    with pytest.raises(ValueError, match="duplicate Lodge capability"):
        CapabilityCatalog([_Tool("query_shared"), _Tool("query_shared")])


def test_hidden_arguments_leave_the_schema_and_are_refused_when_passed() -> None:
    from backend.core.agent.capability_catalog import HiddenArgumentError

    class _Scoped(_Tool):
        def schema(self) -> dict:
            return {
                "name": self._name,
                "description": "shared capability",
                "parameters": {
                    "type": "object",
                    "properties": {"project_id": {"type": "string"}, "limit": {"type": "integer"}},
                },
            }

    catalog = CapabilityCatalog(
        [_Scoped("query_shared")], hidden_arguments={"query_shared": frozenset({"project_id"})}
    )

    assert set(catalog.describe("query_shared")["parameters"]["properties"]) == {"limit"}
    assert set(catalog.schemas[0]["parameters"]["properties"]) == {"limit"}
    catalog.check_arguments("query_shared", {"limit": 3})
    with pytest.raises(HiddenArgumentError, match="project_id"):
        catalog.check_arguments("query_shared", {"project_id": "x"})
    # The tool itself still declares the argument for the agent shell.
    assert "project_id" in catalog.resolve("query_shared").schema()["parameters"]["properties"]
