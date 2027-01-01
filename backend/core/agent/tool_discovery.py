"""Codex-style deferred tool discovery for the Lodge agent loop."""

from __future__ import annotations

import difflib
import json
import math
import re
from collections import Counter
from dataclasses import dataclass
from typing import Any, Iterable

from backend.core.agent.contracts import AgentInvocationContext, Tool
from backend.core.agent.loop.model_payload import PageSpec
from backend.core.agent.permissions import ToolPreview

_TOKEN_RE = re.compile(r"[a-z0-9]+")
_ROUTING_STOP_WORDS = frozenset(
    {
        "action",
        "actions",
        "control",
        "find",
        "query",
        "tool",
        "tools",
        "use",
        "workspace",
        "workspaces",
    }
)
DEFAULT_TOOL_SEARCH_LIMIT = 8
DEFAULT_INTENT_TOOL_LIMIT = 6
DEFAULT_INTENT_SCHEMA_CHAR_BUDGET = 48_000
# How many nearest suggestions a query with no matching term returns.
NEAREST_SUGGESTION_LIMIT = 5
# Minimum similarity for a misspelled query term to stand in for a catalog term.
_CLOSE_TERM_CUTOFF = 0.75


_SELECT_PREFIX = "select:"


def _singular(token: str) -> str:
    """Fold a plural to its singular so "assumptions" finds "assumption".

    Applied to queries and tool text alike, so an imperfect fold (``status``
    to ``statu``) still matches itself; it only has to be consistent.
    """

    if len(token) > 4 and token.endswith("ies"):
        return token[:-3] + "y"
    if len(token) > 3 and token.endswith("s") and not token.endswith("ss"):
        return token[:-1]
    return token


def _tokens(value: str) -> list[str]:
    return [
        _singular(token)
        for token in _TOKEN_RE.findall(value.casefold().replace("_", " "))
        if token not in _ROUTING_STOP_WORDS
    ]


def _selected_names(query: str) -> list[str] | None:
    """Exact names from a ``select:a,b`` query, as load_skill tells agents to send."""

    if not query.casefold().startswith(_SELECT_PREFIX):
        return None
    return [name.strip() for name in query[len(_SELECT_PREFIX) :].split(",") if name.strip()]


def _schema_search_text(schema: Any) -> str:
    parts: list[str] = []
    if isinstance(schema, dict):
        for key, value in schema.items():
            if key in {"name", "description", "title"} and isinstance(value, str):
                parts.append(value)
            elif key == "properties" and isinstance(value, dict):
                parts.extend(str(name) for name in value)
                parts.extend(_schema_search_text(item) for item in value.values())
            elif key in {"items", "anyOf", "oneOf", "allOf"}:
                parts.append(_schema_search_text(value))
    elif isinstance(schema, list):
        parts.extend(_schema_search_text(item) for item in schema)
    return " ".join(part for part in parts if part)


class ToolWrapper(Tool):
    """Delegate every tool contract method to a wrapped tool.

    A wrapper alone never changes whether the model sees a schema: it
    delegates :meth:`Tool.is_deferred`, and only :class:`DeferredTool`
    declares a tool withheld from the initial manifest.
    """

    def __init__(self, tool: Tool) -> None:
        self._tool = tool

    def name(self) -> str:
        return self._tool.name()

    @property
    def wrapped_tool(self) -> Tool:
        """The dispatchable tool represented by this deferred entry."""

        return self._tool

    def schema(self) -> dict:
        return self._tool.schema()

    async def execute(self, tool_input: dict) -> Any:
        return await self._tool.execute(tool_input)

    def is_read_only(self) -> bool:
        return self._tool.is_read_only()

    def search_hint(self) -> str | None:
        return self._tool.search_hint()

    def delegation_capabilities(self) -> frozenset[str] | None:
        return self._tool.delegation_capabilities()

    def mutation_kind(self, tool_input: dict[str, Any]) -> str:
        return self._tool.mutation_kind(tool_input)

    def preview(self, tool_input: dict[str, Any]) -> ToolPreview | None:
        return self._tool.preview(tool_input)

    def set_invocation_context(self, context: AgentInvocationContext) -> None:
        super().set_invocation_context(context)
        self._tool.set_invocation_context(context)

    def requires_source_refs(self) -> bool:
        return self._tool.requires_source_refs()

    def uncitable_reason(self, result: Any) -> str | None:
        return self._tool.uncitable_reason(result)

    def history_token_budget(self) -> int | None:
        return self._tool.history_token_budget()

    def is_deferred(self) -> bool:
        return self._tool.is_deferred()

    def paged_collections(self) -> dict[str, PageSpec]:
        return self._tool.paged_collections()


@dataclass(frozen=True)
class ToolRanking:
    """Catalog positions ordered best first.

    ``relevant`` is False when no query term matched any tool and the
    positions are the nearest suggestions by spelling or name instead.
    """

    indexes: tuple[int, ...]
    relevant: bool


class DeferredTool(ToolWrapper):
    """Keep a real tool dispatchable while omitting it from the initial prompt."""

    def __init__(self, tool: Tool, *, source: str) -> None:
        super().__init__(tool)
        self.source = source

    def is_deferred(self) -> bool:
        return True


_LIMITED_BY_DATA_ACCESS = (
    "Some tools, including the ones that change apps, files and record types, are off in "
    "this chat because a data access rule limits what this person can see or edit here. "
    "Their role is not the cause and retrying will not help. If they need such a tool, tell "
    "them this, and that a project administrator can change the rule."
)


class ToolSearchTool(Tool):
    """Search deferred tool metadata and load matching real tool schemas."""

    def __init__(
        self, tools: Iterable[DeferredTool], *, limited_by_data_access: bool = False
    ) -> None:
        self._tools = tuple(tools)
        self._limited_by_data_access = limited_by_data_access
        # Tokenised once here: every search scores every document, so
        # re-tokenising the tool text per query would redo this work each call.
        self._document_terms = tuple(
            Counter(_tokens(self._search_text(tool))) for tool in self._tools
        )
        self._document_frequencies = Counter(
            token for terms in self._document_terms for token in terms
        )
        self._average_length = (
            sum(sum(terms.values()) for terms in self._document_terms) / len(self._document_terms)
            if self._document_terms
            else 0.0
        )

    def name(self) -> str:
        return "tool_search"

    def schema(self) -> dict:
        sources = ", ".join(sorted({tool.source for tool in self._tools}))
        return {
            "name": self.name(),
            "description": (
                "Search deferred tool metadata and expose matching real tools for "
                "the next model call. Use this whenever the needed capability is "
                f"not in the initial tool list. Available sources: {sources}."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": (
                            "Capability or operation to find, in plain words (for "
                            "example 'propose a change to a record'), or "
                            "'select:name_a,name_b' to load tools by exact name."
                        ),
                    },
                    "limit": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": DEFAULT_TOOL_SEARCH_LIMIT,
                        "default": DEFAULT_TOOL_SEARCH_LIMIT,
                    },
                    "offset": {
                        "type": "integer",
                        "minimum": 0,
                        "default": 0,
                    },
                },
                "required": ["query"],
            },
        }

    async def execute(self, tool_input: dict) -> dict:
        query = str(tool_input.get("query") or "").strip()
        if not query:
            return {"error": "query must not be empty", "retryable": True}
        raw_limit = tool_input.get("limit", DEFAULT_TOOL_SEARCH_LIMIT)
        try:
            limit = max(1, min(int(raw_limit), DEFAULT_TOOL_SEARCH_LIMIT))
            offset = max(0, int(tool_input.get("offset") or 0))
        except (TypeError, ValueError):
            return {"error": "limit and offset must be integers", "retryable": True}

        ranking = self.rank(query)
        tools = self._within_budget(
            ranking.indexes,
            limit=limit,
            offset=offset,
            # Tools asked for by name all load. Dropping some told the agent it
            # had a capability and then left it without one.
            schema_char_budget=(
                None if _selected_names(query) is not None else DEFAULT_INTENT_SCHEMA_CHAR_BUDGET
            ),
        )
        total = len(ranking.indexes)
        next_offset = offset + len(tools)
        message = (
            "The tools in loaded_tool_names are now callable with their complete "
            "schemas on the next model turn. Use them directly; do not report a "
            "listed capability as unavailable."
        )
        if not ranking.relevant:
            message = (
                "No tool matched the query's terms; loaded_tool_names are the nearest "
                "suggestions by spelling and name. " + message
            )
            if self._limited_by_data_access:
                message = f"{_LIMITED_BY_DATA_ACCESS} {message}"
        return {
            "loaded_tool_names": [tool.name() for tool in tools],
            "loaded_count": len(tools),
            "offset": offset,
            "has_more": next_offset < total,
            "next_offset": next_offset if next_offset < total else None,
            "match": "relevant" if ranking.relevant else "nearest",
            "message": message,
            "render_hint": "tool_search",
        }

    def paged_collections(self) -> dict[str, PageSpec]:
        names_page = PageSpec(
            path="loaded_tool_names",
            offset_param="offset",
            limit_param="limit",
            carry_params=("query",),
        )
        return {"loaded_tool_names": names_page}

    def matching_tools(
        self,
        query: str,
        *,
        limit: int = DEFAULT_TOOL_SEARCH_LIMIT,
        offset: int = 0,
        schema_char_budget: int | None = None,
    ) -> tuple[DeferredTool, ...]:
        """Return the best matching deferred tools without executing a model turn.

        Research requests use this same deterministic ranking to seed a small
        request-relevant manifest. The remaining tools stay discoverable through
        this tool, so routing reduces repeated schema cost without removing a
        capability or relying on a model-specific transport.
        """

        return self._within_budget(
            self.rank(query).indexes,
            limit=limit,
            offset=offset,
            schema_char_budget=schema_char_budget,
        )

    def _within_budget(
        self,
        ranked: tuple[int, ...],
        *,
        limit: int,
        offset: int,
        schema_char_budget: int | None,
    ) -> tuple[DeferredTool, ...]:
        bounded_limit = max(1, min(int(limit), DEFAULT_TOOL_SEARCH_LIMIT))
        candidates = ranked[max(0, int(offset)) : max(0, int(offset)) + bounded_limit]
        selected: list[DeferredTool] = []
        serialized_chars = 0
        for index in candidates:
            tool = self._tools[index]
            schema_chars = len(
                json.dumps(tool.schema(), sort_keys=True, separators=(",", ":"), default=str)
            )
            if (
                schema_char_budget is not None
                and selected
                and serialized_chars + schema_chars > schema_char_budget
            ):
                break
            selected.append(tool)
            serialized_chars += schema_chars
        return tuple(selected)

    def rank(self, query: str) -> ToolRanking:
        """Rank every tool for ``query``; never return an empty ranking.

        Term matches are ranked by BM25 over each tool's name, hint, and
        schema text. When no term matches (a misspelling, or a phrase the
        catalog words differently), misspelled terms are first replaced by
        close catalog terms; failing that, tools are ranked by name
        similarity. Either fallback is labeled ``relevant=False`` so callers
        can say the results are suggestions rather than matches.
        """

        selected = _selected_names(query)
        if selected is not None:
            index_by_name = {tool.name(): index for index, tool in enumerate(self._tools)}
            found = tuple(index_by_name[name] for name in selected if name in index_by_name)
            if found:
                return ToolRanking(found, relevant=True)
            return ToolRanking(self._nearest(" ".join(selected)), relevant=False)
        matches = self._bm25_ranking(_tokens(query))
        if matches:
            return ToolRanking(matches, relevant=True)
        return ToolRanking(self._nearest(query), relevant=False)

    def _bm25_ranking(self, terms: list[str]) -> tuple[int, ...]:
        scored = [
            (score, index)
            for index, frequencies in enumerate(self._document_terms)
            if (score := self._bm25(terms, frequencies)) > 0
        ]
        scored.sort(key=lambda item: (-item[0], self._tools[item[1]].name()))
        return tuple(index for _score, index in scored)

    def _nearest(self, query: str) -> tuple[int, ...]:
        if not self._tools:
            return ()
        terms = _tokens(query)
        vocabulary = list(self._document_frequencies)
        corrected = [
            close
            for term in terms
            for close in difflib.get_close_matches(term, vocabulary, n=3, cutoff=_CLOSE_TERM_CUTOFF)
        ]
        spelled = self._bm25_ranking(corrected)
        if spelled:
            return spelled[:NEAREST_SUGGESTION_LIMIT]
        needle = " ".join(terms) or query.casefold().replace("_", " ")
        by_name = sorted(
            range(len(self._tools)),
            key=lambda index: (
                -difflib.SequenceMatcher(
                    None, needle, self._tools[index].name().replace("_", " ")
                ).ratio(),
                self._tools[index].name(),
            ),
        )
        return tuple(by_name[:NEAREST_SUGGESTION_LIMIT])

    def is_read_only(self) -> bool:
        return True

    @staticmethod
    def _search_text(tool: DeferredTool) -> str:
        schema = tool.schema()
        return " ".join(
            part
            for part in (
                tool.name(),
                tool.name().replace("_", " "),
                tool.search_hint() or "",
                _schema_search_text(schema),
                tool.source,
            )
            if part
        )

    def _bm25(self, terms: list[str], frequencies: Counter[str]) -> float:
        document_length = sum(frequencies.values())
        document_count = len(self._document_terms)
        if not terms or not document_count:
            return 0.0
        score = 0.0
        for term in terms:
            frequency = frequencies[term]
            if frequency == 0:
                continue
            document_frequency = self._document_frequencies[term]
            inverse_frequency = math.log(
                1 + (document_count - document_frequency + 0.5) / (document_frequency + 0.5)
            )
            normalization = frequency + 1.5 * (
                1 - 0.75 + 0.75 * document_length / max(self._average_length, 1.0)
            )
            score += inverse_frequency * frequency * 2.5 / normalization
        return score


def initially_visible_tools(tools: Iterable[Tool]) -> list[Tool]:
    return [tool for tool in tools if not tool.is_deferred()]


def load_deferred_tool_schemas(
    result: dict[str, Any],
    *,
    tools: dict[str, Tool],
    deferred_names: set[str],
    loaded_names: set[str],
    schemas: list[dict[str, Any]],
) -> list[str]:
    """Add validated search results to the next provider tool manifest."""

    requested = result.get("loaded_tool_names")
    if not isinstance(requested, list):
        return []
    loaded: list[str] = []
    for name in requested:
        if not isinstance(name, str) or name not in deferred_names or name in loaded_names:
            continue
        schemas.append({"type": "function", "function": tools[name].schema()})
        loaded_names.add(name)
        loaded.append(name)
    return loaded


__all__ = [
    "NEAREST_SUGGESTION_LIMIT",
    "DEFAULT_TOOL_SEARCH_LIMIT",
    "DEFAULT_INTENT_TOOL_LIMIT",
    "DEFAULT_INTENT_SCHEMA_CHAR_BUDGET",
    "DeferredTool",
    "ToolRanking",
    "ToolSearchTool",
    "ToolWrapper",
    "initially_visible_tools",
    "load_deferred_tool_schemas",
]
