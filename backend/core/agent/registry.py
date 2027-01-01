"""Categorized tool registry for the agent loop.

Tools are split into three tiers:

- **core**: foundational capabilities available in every conversation
- **query**: project-aware read and construction capabilities
- **control**: workspace-specific capabilities

For live research turns, the registry exposes a compact working set selected
from the request and active workspace. Every other registered
tool remains dispatchable through deferred discovery. Legacy non-conversation
callers can still request the complete manifest.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from backend.core.agent.contracts import Tool
from backend.core.agent.tool_discovery import (
    DEFAULT_INTENT_SCHEMA_CHAR_BUDGET,
    DEFAULT_INTENT_TOOL_LIMIT,
    DeferredTool,
    ToolSearchTool,
)

_ALWAYS_VISIBLE_CORE_TOOLS = frozenset(
    {
        "get_goal",
        "create_goal",
        "update_goal",
        "update_plan",
        # The park primitive has to be visible without discovery: a run
        # that has to search for it will poll instead.
        "await_background_work",
        # Asking the person has to be as cheap to find as guessing, or the
        # agent guesses.
        "ask_user",
        "load_skill",
        "control_project_branch",
        "open_workspace_tab",
        "close_workspace_tab",
        "switch_active_workspace",
        "read_workspace_state",
    }
)

_SHELL_VISIBLE_CORE_TOOLS = frozenset(
    {
        "get_goal",
        "create_goal",
        "update_goal",
        "update_plan",
        "await_background_work",
        # Asking the person has to be as cheap to find as guessing, or the
        # agent guesses.
        "ask_user",
        "load_skill",
        # Loading someone's data is the first step of nearly every build, and
        # hunting for how to do it used to take longer than the load.
        "load_records",
    }
)

# Read-only workhorses the shell runtime also exposes as typed function tools,
# in the order the model sees them, with the purpose the runtime prompt states
# for each one present. A typed call skips the shell round trip, needs no
# discovery step, and returns structured JSON the loop can page, the same
# contract an external agent gets over MCP. Anything not listed here stays
# callable from the shell SDK and loadable through ``tool_search``.
SHELL_NATIVE_READ_TOOLS: dict[str, str] = {
    "get_project_overview": "what the project holds",
    "search_project_assets": "finding anything by name or meaning",
    "query_ontology": "records by type, id, or property",
    "traverse_ontology": "following relationships",
    "query_project_sql": "read-only SQL over tables and ontology relations",
    "list_documents": "listing documents",
    "search_documents": "searching document text",
    "get_chunk_context": "reading around a document passage",
}


@dataclass
class ConversationContext:
    """Lightweight snapshot of what matters for tool selection."""

    active_workspaces: list[str] = field(default_factory=list)
    user_role: str = "user"
    project_features: list[str] = field(default_factory=list)
    # None preserves the full legacy manifest for non-conversation callers.
    # Research turns pass the current request plus durable goal objective so
    # the registry can seed a compact, relevant working set.
    request_text: str | None = None


class ToolRegistry:
    """Categorized tool store with a manifest builder.

    Usage::

        registry = ToolRegistry()
        registry.register_core(SearchDocumentsTool(...))
        registry.register_query(QueryOntologyTool(...))
        registry.register_control("network", ControlNetworkWorkspaceTool(...))

        tools = registry.manifest(ConversationContext(active_workspaces=["network"]))
    """

    def __init__(self, *, authorize=None, visible=None) -> None:
        self._authorize = authorize or (lambda tool: tool)
        self._visible = visible or (lambda tool: True)
        self._core: list[Tool] = []
        self._query: list[Tool] = []
        self._control: dict[str, list[Tool]] = {}
        self._tool_names: set[str] = set()

    def register_core(self, tool: Tool) -> None:
        self._validate_tool(tool)
        if self._visible(tool):
            self._core.append(self._authorize(tool))

    def register_query(self, tool: Tool) -> None:
        self._validate_tool(tool)
        if self._visible(tool):
            self._query.append(self._authorize(tool))

    def register_control(self, workspace_type: str, tool: Tool) -> None:
        self._validate_tool(tool)
        if self._visible(tool):
            self._control.setdefault(workspace_type, []).append(self._authorize(tool))

    def _validate_tool(self, tool: Tool) -> None:
        if not isinstance(tool, Tool):
            raise TypeError("Agent tools must subclass backend.core.agent.contracts.Tool")

        name = tool.name()
        if not isinstance(name, str) or not name:
            raise ValueError("Agent tool names must be non-empty strings")
        if name in self._tool_names:
            raise ValueError(f"Duplicate agent tool name registered: {name}")

        schema = tool.schema()
        if not isinstance(schema, dict):
            raise ValueError(f"Agent tool {name} returned a non-dict schema")
        if schema.get("name") != name:
            raise ValueError(f"Agent tool {name} schema name must match tool.name()")
        if not isinstance(schema.get("description"), str) or not schema["description"]:
            raise ValueError(f"Agent tool {name} schema must include a description")

        parameters = schema.get("parameters")
        if not isinstance(parameters, dict) or parameters.get("type") != "object":
            raise ValueError(f"Agent tool {name} schema parameters must be an object schema")

        self._validate_permission_contract(tool, name)
        self._validate_paging_contract(tool, name, parameters)
        self._tool_names.add(name)

    @staticmethod
    def _validate_paging_contract(tool: Tool, name: str, parameters: dict) -> None:
        """Refuse a paging declaration the tool could not actually honour.

        ``paged_collections`` is what the loop turns into a concrete "call me
        again like this" when it has to shorten a result. If the declared
        offset/limit parameters are not in the tool's own schema, that handle
        is a call the tool would reject -- strictly worse than admitting the
        remainder is unreachable, because the agent will burn turns on it and
        conclude the data is broken rather than the tool.

        Only the declaration is checked. Whether a tool *should* declare
        paging depends on whether its collections can grow, which registration
        cannot know; the runner logs that case at warning when a shortened
        collection turns out to have no handle.
        """

        declared = tool.paged_collections()
        if declared and not isinstance(declared, dict):
            raise ValueError(f"Agent tool {name} paged_collections() must return a dict")

        properties = parameters.get("properties")
        known = set(properties) if isinstance(properties, dict) else set()

        # The converse check, which catches the drift case registration *can*
        # see: a tool that accepts offset is paged by construction, so failing
        # to declare it means the loop will report its shortened collections as
        # unreachable even though the caller could have fetched the rest. The
        # forward direction ("this collection can grow, so it needs paging") is
        # not knowable here and is caught at runtime instead.
        if not declared and "offset" in known:
            raise ValueError(
                f"Agent tool {name} accepts an offset parameter but declares no "
                "paged_collections(); the loop cannot tell an agent how to fetch "
                "the rest of a shortened collection it could have paged"
            )
        if not declared:
            return
        for path, spec in declared.items():
            if not isinstance(path, str) or not path:
                raise ValueError(
                    f"Agent tool {name} declared a paged collection with an empty path"
                )
            required = [spec.offset_param, *([spec.limit_param] if spec.limit_param else [])]
            missing = [param for param in required if param not in known]
            if missing:
                raise ValueError(
                    f"Agent tool {name} declares paging for {path!r} via {missing}, "
                    "which its schema does not accept; the loop would hand the "
                    "agent a call this tool rejects"
                )
            unknown_carry = [param for param in spec.carry_params if param not in known]
            if unknown_carry:
                raise ValueError(
                    f"Agent tool {name} declares carry_params {unknown_carry} for "
                    f"{path!r}, which its schema does not accept"
                )

    @staticmethod
    def _validate_permission_contract(tool: Tool, name: str) -> None:
        """Refuse to register a mutating tool that cannot be approved.

        The permission rail is only worth anything if nothing can opt out
        of it, and the way tools opt out is by inheriting the defaults and
        never thinking about it. Failing at registration turns that into a
        loud startup error in CI instead of a silent unprompted write in
        production months later.

        Read-only tools are exempt: they are never gated, so a preview
        would be dead weight on the majority of the registry.
        """
        if tool.is_read_only():
            return

        if type(tool).mutation_kind is Tool.mutation_kind:
            raise ValueError(
                f"Agent tool {name} mutates state but does not override "
                "mutation_kind(); classify it or mark it read-only"
            )

        # Both overrides are required, with no inference. Probing
        # ``mutation_kind({})`` was tempting and wrong: tools like
        # exec_project_sql are a read without ``save_as`` and a write with
        # it, so an empty probe reports the harmless branch and would wave
        # through a tool that can still mutate. A SESSION tool overrides
        # preview to return None explicitly, which costs three lines and
        # leaves the opt-out visible in the tool rather than inferred here.
        if type(tool).preview is Tool.preview:
            raise ValueError(
                f"Agent tool {name} mutates state but does not override "
                "preview(); an operator cannot approve what it cannot see"
            )

    def manifest(self, context: ConversationContext) -> list[Tool]:
        """Assemble the tool list for a conversation.

        With request text, only foundational core tools, request-relevant tools,
        and controls for the active workspace are initially visible. Every
        other registered tool remains dispatchable as a deferred tool
        discoverable through ``tool_search``. Without request text, core and
        query tools retain the complete legacy manifest.

        The manifest does not mutate tools after registration.
        """
        tools: list[Tool] = []
        routed = context.request_text is not None
        deferred: list[DeferredTool] = []
        if routed:
            for tool in self._core:
                if tool.name() in _ALWAYS_VISIBLE_CORE_TOOLS:
                    tools.append(tool)
                else:
                    deferred.append(DeferredTool(tool, source="core"))
            deferred.extend(DeferredTool(tool, source="query") for tool in self._query)
        else:
            tools.extend(self._core)
            tools.extend(self._query)
        active = set(context.active_workspaces)
        for workspace_type, controls in self._control.items():
            if workspace_type in active and not routed:
                tools.extend(controls)
            else:
                deferred.extend(
                    DeferredTool(
                        tool,
                        source=(
                            f"active {workspace_type}"
                            if workspace_type in active
                            else workspace_type
                        ),
                    )
                    for tool in controls
                )
        if deferred:
            search = ToolSearchTool(deferred)
            if routed and context.request_text:
                routing_text = " ".join(
                    [context.request_text, *(f"active {kind}" for kind in sorted(active))]
                )
                selected = search.matching_tools(
                    routing_text,
                    limit=DEFAULT_INTENT_TOOL_LIMIT,
                    schema_char_budget=DEFAULT_INTENT_SCHEMA_CHAR_BUDGET,
                )
                selected_names = {tool.name() for tool in selected}
                selected_by_name = {tool.name(): tool.wrapped_tool for tool in selected}
                tools.extend(selected_by_name[name] for name in sorted(selected_by_name))
                deferred = [tool for tool in deferred if tool.name() not in selected_names]
                search = ToolSearchTool(deferred)
            if deferred:
                tools.append(search)
                tools.extend(deferred)
        return tools

    def shell_manifest(
        self,
        shell: Tool | None,
        *,
        allow_goal_creation: bool = True,
        goal_tools_visible: bool = True,
        allowed_tool_names: frozenset[str] | None = None,
        limited_by_data_access: bool = False,
    ) -> list[Tool]:
        """Return the model-facing manifest used by the shell runtime.

        Every domain capability remains in :meth:`all_tools` and is generated
        into the sandbox SDK. The read-only workhorses in
        ``SHELL_NATIVE_READ_TOOLS`` are also typed tools, and every other
        capability is loadable through ``tool_search``. Goal controls stay
        model-facing because the loop itself observes their results to drive
        durable continuation.
        """
        withheld = set() if allow_goal_creation else {"create_goal"}
        if not goal_tools_visible:
            withheld.update({"get_goal", "update_goal"})
        delegated = [
            tool
            for tool in self.all_tools
            if tool.name() not in withheld
            and (allowed_tool_names is None or tool.name() in allowed_tool_names)
        ]
        core = [tool for tool in delegated if tool.name() in _SHELL_VISIBLE_CORE_TOOLS]
        native: list[Tool] = []
        if shell is not None:
            by_name = {tool.name(): tool for tool in delegated}
            native = [
                by_name[name]
                for name in SHELL_NATIVE_READ_TOOLS
                if name in by_name and by_name[name].is_read_only()
            ]
        visible_names = {tool.name() for tool in (*core, *native)}
        source = "shell SDK" if shell is not None else "project tools"
        deferred = [
            DeferredTool(tool, source=source)
            for tool in delegated
            if tool.name() not in visible_names
        ]
        # Deferred tools have no direct caller unless the model can load their
        # schemas, so tool_search accompanies them whether or not the shell is
        # present: a role that withholds the shell keeps its delegated
        # capabilities, and a shell-enabled model can call any capability as a
        # typed tool instead of scripting it.
        search = (
            [ToolSearchTool(deferred, limited_by_data_access=limited_by_data_access)]
            if deferred
            else []
        )
        if shell is not None:
            return [*core, *native, shell, *search, *deferred]
        return [*core, *search, *deferred]

    @property
    def all_tools(self) -> list[Tool]:
        """Every registered capability, de-duplicated in registration order."""
        ordered = [*self._core, *self._query]
        for tools in self._control.values():
            ordered.extend(tools)
        seen: set[str] = set()
        result: list[Tool] = []
        for tool in ordered:
            if tool.name() in seen:
                continue
            seen.add(tool.name())
            result.append(tool)
        return result

    @property
    def core_tools(self) -> list[Tool]:
        return list(self._core)

    @property
    def query_tools(self) -> list[Tool]:
        return list(self._query)

    @property
    def control_tools(self) -> dict[str, list[Tool]]:
        return {k: list(v) for k, v in self._control.items()}
