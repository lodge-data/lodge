"""Shared catalog over executable Lodge agent capabilities."""

from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from typing import Any, Iterable

from backend.core.agent.contracts import Tool
from backend.core.agent.tool_discovery import DeferredTool, ToolSearchTool


class HiddenArgumentError(ValueError):
    """A caller passed an argument the catalog keeps for the agent shell alone."""


class CapabilityCatalog:
    """Index real tools once for shell and App Workspace SDK adapters."""

    def __init__(
        self,
        tools: Iterable[Tool],
        *,
        app_workspace_allowlist: frozenset[str] | None = None,
        app_workspace_mutation_allowlist: frozenset[str] = frozenset(),
        hidden_arguments: Mapping[str, frozenset[str]] | None = None,
    ) -> None:
        # Arguments of a tool this catalog's caller may not see or pass, by tool name.
        self._hidden = dict(hidden_arguments or {})
        indexed: dict[str, Tool] = {}
        for tool in tools:
            name = tool.name()
            if name in indexed:
                raise ValueError(f"duplicate Lodge capability: {name}")
            if app_workspace_allowlist is not None:
                if name not in app_workspace_allowlist:
                    raise ValueError(f"capability is not exposed to App Workspace: {name}")
                if not tool.is_read_only() and name not in app_workspace_mutation_allowlist:
                    raise ValueError(f"App Workspace capability must be read-only: {name}")
            indexed[name] = tool
        self._tools = indexed
        self._search_index: tuple[tuple[str, ...], ToolSearchTool] | None = None

    def _schema(self, name: str) -> dict:
        schema = deepcopy(self._tools[name].schema())
        properties = schema.get("parameters", {}).get("properties", {})
        for hidden in self._hidden.get(name, frozenset()):
            properties.pop(hidden, None)
        return schema

    @property
    def schemas(self) -> list[dict]:
        return [self._schema(name) for name in sorted(self._tools)]

    def check_arguments(self, name: str, arguments: Mapping[str, Any]) -> None:
        """Refuse an argument this catalog hides from its caller."""

        present = sorted(self._hidden.get(name, frozenset()) & set(arguments))
        if present:
            raise HiddenArgumentError(f"{name} does not accept {', '.join(present)} here")

    def summary(self, name: str) -> dict:
        return {
            "name": name,
            "description": self.describe(name)["description"],
            "read_only": self.resolve(name).is_read_only(),
        }

    def summaries(self) -> list[dict]:
        return [self.summary(name) for name in sorted(self._tools)]

    def search(self, query: str) -> tuple[list[str], bool]:
        """Rank capability names for ``query`` with ``tool_search``'s ranking.

        Never empty for a nonempty catalog: when no term matches, the names
        are the nearest suggestions and the flag is ``False``.
        """

        if self._search_index is None:
            names = tuple(sorted(self._tools))
            index = ToolSearchTool(
                DeferredTool(self._tools[name], source="Lodge SDK") for name in names
            )
            self._search_index = (names, index)
        names, index = self._search_index
        ranking = index.rank(query)
        return [names[position] for position in ranking.indexes], ranking.relevant

    def describe(self, name: str) -> dict:
        self.resolve(name)
        return self._schema(name)

    def resolve(self, name: str) -> Tool:
        tool = self._tools.get(name)
        if tool is None:
            raise KeyError(name)
        return tool


__all__ = ["CapabilityCatalog", "HiddenArgumentError"]
