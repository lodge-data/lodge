"""The in-app agent gets the typed surface an external MCP agent gets.

Covers the shell manifest (typed read tools plus tool_search beside the
shell), ranked capability search in the broker and the ``lodge`` CLI, per-call
SDK result files, the runtime prompt, and the bounded project context block.
Shell output previews are in ``test_shell_output_preview.py``.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import uuid
from pathlib import Path

import pytest

from backend.core.agent.capability_catalog import CapabilityCatalog
from backend.core.agent.contracts import AgentInvocationContext, Tool
from backend.core.agent.permissions import ToolPreview
from backend.core.agent.project_context import (
    PROJECT_CONTEXT_MAX_CHARS,
    load_project_context,
    render_project_context,
)
from backend.core.agent.prompts import build_system_prompt
from backend.core.agent.registry import SHELL_NATIVE_READ_TOOLS, ToolRegistry
from backend.core.agent.shell_runtime import session as shell_session
from backend.core.agent.shell_runtime.broker import CapabilityBroker, capability_socket_path
from backend.core.agent.shell_runtime.cli_source import CLI_INLINE_CHARS
from backend.core.agent.shell_runtime.limits import STDOUT_PREVIEW_CHARS
from backend.core.agent.shell_runtime.runtime_files import stage_runtime_files
from backend.core.agent.shell_runtime.tool import AgentShellTool
from backend.core.agent.tool_discovery import (
    NEAREST_SUGGESTION_LIMIT,
    DeferredTool,
    ToolSearchTool,
    ToolWrapper,
    initially_visible_tools,
)

pytestmark = pytest.mark.unit


class _NamedTool(Tool):
    def __init__(self, name: str, description: str = "", *, read_only: bool = True) -> None:
        self._name = name
        self._description = description or f"{name.replace('_', ' ')} capability"
        self._read_only = read_only

    def name(self) -> str:
        return self._name

    def schema(self) -> dict:
        return {
            "name": self._name,
            "description": self._description,
            "parameters": {"type": "object", "properties": {"query": {"type": "string"}}},
        }

    async def execute(self, tool_input: dict) -> dict:
        return {"tool": self._name, "input": tool_input}

    def is_read_only(self) -> bool:
        return self._read_only

    def mutation_kind(self, tool_input: dict) -> str:
        return "record_write"

    def preview(self, tool_input: dict) -> ToolPreview:
        return ToolPreview(summary=f"Run {self._name}", subject=self._name)


def _context() -> AgentInvocationContext:
    return AgentInvocationContext(
        conversation_id=uuid.uuid4(),
        model_id="test-model",
        tool_name="execute_shell",
        tool_call_id="call-1",
        turn_index=1,
        user_id=uuid.uuid4(),
        permission_mode="auto",
    )


def _catalog() -> list[Tool]:
    return [
        _NamedTool("get_project_overview", "Overview of what the project holds: counts."),
        _NamedTool("query_ontology", "Read ontology records by type, id, or property."),
        _NamedTool("traverse_ontology", "Follow relationships between ontology records."),
        _NamedTool("web_search", "Search the public web for current pages."),
        _NamedTool("write_record", "Write one governed record.", read_only=False),
    ]


def _registry(*, authorize=None) -> ToolRegistry:
    registry = ToolRegistry(authorize=authorize)
    registry.register_core(_NamedTool("get_goal"))
    registry.register_core(_NamedTool("update_plan"))
    for tool in _catalog():
        registry.register_query(tool)
    # A mutating tool that shares a native name must never become a typed
    # shortcut: native exposure is for read-only workhorses only.
    registry.register_query(_NamedTool("search_project_assets", read_only=False))
    return registry


def _shell(registry: ToolRegistry) -> AgentShellTool:
    return AgentShellTool(conversation_id=uuid.uuid4(), capabilities=registry.all_tools)


def test_shell_manifest_exposes_typed_read_tools_and_tool_search_beside_the_shell() -> None:
    registry = _registry()

    manifest = registry.shell_manifest(_shell(registry))

    visible = [tool.name() for tool in initially_visible_tools(manifest)]
    assert visible == [
        "get_goal",
        "update_plan",
        "get_project_overview",
        "query_ontology",
        "traverse_ontology",
        "execute_shell",
        "tool_search",
    ]
    deferred = {tool.name() for tool in manifest if tool.is_deferred()}
    assert deferred == {"web_search", "write_record", "search_project_assets"}


def test_authorization_wrappers_stay_model_visible() -> None:
    # Production registries wrap every tool for execution-time authority. A
    # wrapper that counted as deferred hid every core and typed tool, which
    # left the model with execute_shell alone.
    registry = _registry(authorize=ToolWrapper)

    manifest = registry.shell_manifest(_shell(registry))

    visible = {tool.name() for tool in initially_visible_tools(manifest)}
    assert {"get_goal", "get_project_overview", "query_ontology", "tool_search"} <= visible
    assert "web_search" not in visible


def test_wrappers_delegate_whether_a_tool_is_deferred() -> None:
    tool = _NamedTool("web_search")

    assert ToolWrapper(tool).is_deferred() is False
    assert DeferredTool(tool, source="shell SDK").is_deferred() is True
    assert ToolWrapper(DeferredTool(tool, source="shell SDK")).is_deferred() is True


def test_delegation_limits_typed_tools_and_tool_search_to_delegated_names() -> None:
    registry = _registry()

    manifest = registry.shell_manifest(
        _shell(registry),
        allowed_tool_names=frozenset({"get_goal", "query_ontology", "web_search"}),
    )

    names = {tool.name() for tool in manifest}
    assert names == {"get_goal", "query_ontology", "execute_shell", "tool_search", "web_search"}
    search = next(tool for tool in manifest if tool.name() == "tool_search")
    loadable = search.matching_tools("select:web_search,query_ontology,write_record")
    assert [tool.name() for tool in loadable] == ["web_search"]


def test_native_read_tool_list_names_only_read_workhorses() -> None:
    assert next(iter(SHELL_NATIVE_READ_TOOLS)) == "get_project_overview"
    assert all(SHELL_NATIVE_READ_TOOLS.values())
    assert not any(
        name.startswith(("control_", "update_", "create_")) for name in SHELL_NATIVE_READ_TOOLS
    )


def _search(query: str) -> tuple[list[str], bool]:
    return CapabilityCatalog(_catalog()).search(query)


def test_ranking_puts_the_overview_first_for_a_project_overview_query() -> None:
    names, relevant = _search("project overview")

    assert relevant is True
    assert names[0] == "get_project_overview"


def test_misspelled_query_returns_labeled_nearest_suggestions() -> None:
    names, relevant = _search("ontolgy relatonships")

    assert relevant is False
    assert names[0] == "traverse_ontology"
    assert len(names) <= NEAREST_SUGGESTION_LIMIT


def test_unmatched_query_and_unknown_select_never_return_nothing() -> None:
    for query in ("zzqx", "select:quer_ontology"):
        names, relevant = _search(query)
        assert relevant is False
        assert 0 < len(names) <= NEAREST_SUGGESTION_LIMIT
    assert _search("select:quer_ontology")[0][0] == "query_ontology"


@pytest.mark.asyncio
async def test_tool_search_labels_nearest_suggestions() -> None:
    index = ToolSearchTool(DeferredTool(tool, source="shell SDK") for tool in _catalog())

    result = await index.execute({"query": "zzqx"})

    assert result["match"] == "nearest"
    assert result["loaded_tool_names"]
    assert "nearest suggestions" in result["message"]


def test_broker_search_uses_the_shared_ranking_and_validates_input(tmp_path: Path) -> None:
    broker = CapabilityBroker(
        socket_path=tmp_path / "unused.sock", tools=_catalog(), context=_context()
    )

    first = broker._dispatch({"action": "search", "query": "project overview"})
    paged = broker._dispatch(
        {"action": "search", "query": "ontology records", "offset": 1, "limit": 1}
    )
    nearest = broker._dispatch({"action": "search", "query": "zzqx"})

    assert first["relevant"] is True
    assert first["matches"][0]["name"] == "get_project_overview"
    assert first["matches"][0]["read_only"] is True
    assert len(paged["matches"]) == 1 and paged["offset"] == 1
    assert paged["total"] >= 2
    assert nearest["relevant"] is False and nearest["matches"]
    for bad in ({"query": ""}, {"query": "x", "offset": -1}, {"query": "x", "limit": 0}):
        with pytest.raises(ValueError):
            broker._dispatch({"action": "search", **bad})


def _stage(tmp_path: Path, tools: list[Tool]) -> tuple[Path, Path, dict[str, str]]:
    socket_path = capability_socket_path()
    root = tmp_path / "session"
    runner_dir = root / "shell"
    workdir = root / "work"
    workdir.mkdir(parents=True)
    stage_runtime_files(runner_dir, [tool.schema() for tool in tools])
    results_dir = workdir / ".lodge" / "results" / "command-1"
    env = {
        **os.environ,
        "LODGE_CAPABILITY_SOCKET": str(socket_path),
        "LODGE_RESULTS_DIR": str(results_dir),
        "PYTHONPATH": str(runner_dir / "python"),
    }
    return runner_dir, workdir, env


def test_cli_tools_ranks_and_suggests_instead_of_returning_nothing(tmp_path: Path) -> None:
    tools = _catalog()
    runner_dir, workdir, env = _stage(tmp_path, tools)
    lodge = [sys.executable, str(runner_dir / "bin" / "lodge"), "tools"]

    with CapabilityBroker(
        socket_path=Path(env["LODGE_CAPABILITY_SOCKET"]), tools=tools, context=_context()
    ):
        ranked = subprocess.run(
            [*lodge, "project overview"],
            check=True,
            capture_output=True,
            text=True,
            cwd=workdir,
            env=env,
        )
        suggested = subprocess.run(
            [*lodge, "zzqx"],
            check=True,
            capture_output=True,
            text=True,
            cwd=workdir,
            env=env,
        )

    ranked_lines = ranked.stdout.splitlines()
    assert ranked_lines[0].startswith('Capabilities ranked for "project overview"')
    assert ranked_lines[1].startswith("get_project_overview\t")
    assert 'No capability matched "zzqx"; nearest suggestions' in suggested.stdout
    assert "suggestions; SDK" in suggested.stdout


def test_sdk_saves_each_call_result_and_the_shell_lists_it(tmp_path: Path) -> None:
    tool = _NamedTool("query_ontology", "Read ontology records.")
    runner_dir, workdir, env = _stage(tmp_path, [tool])
    script = (
        "from lodge_agent import query_ontology\n"
        "query_ontology(query='a')\n"
        "query_ontology(query='b')\n"
    )

    with CapabilityBroker(
        socket_path=Path(env["LODGE_CAPABILITY_SOCKET"]), tools=[tool], context=_context()
    ):
        subprocess.run(
            [sys.executable, "-c", script],
            check=True,
            capture_output=True,
            text=True,
            cwd=workdir,
            env=env,
        )

    results_dir = Path(env["LODGE_RESULTS_DIR"])
    listed = shell_session.capability_results(results_dir, workdir)["capability_results"]
    assert [entry["capability"] for entry in listed] == ["query_ontology", "query_ontology"]
    saved = [json.loads((workdir / entry["path"]).read_text()) for entry in listed]
    assert saved == [
        {"input": {"query": "a"}, "tool": "query_ontology"},
        {"input": {"query": "b"}, "tool": "query_ontology"},
    ]


def test_cli_call_prints_inline_below_the_threshold_and_reuses_the_saved_file(
    tmp_path: Path,
) -> None:
    class _BigTool(_NamedTool):
        async def execute(self, tool_input: dict) -> dict:
            return {"rows": ["x" * 100] * (CLI_INLINE_CHARS // 50)}

    tool = _BigTool("query_project_sql")
    runner_dir, workdir, env = _stage(tmp_path, [tool])

    with CapabilityBroker(
        socket_path=Path(env["LODGE_CAPABILITY_SOCKET"]), tools=[tool], context=_context()
    ):
        called = subprocess.run(
            [sys.executable, str(runner_dir / "bin" / "lodge"), "call", tool.name()],
            check=True,
            capture_output=True,
            text=True,
            cwd=workdir,
            env=env,
        )

    envelope = json.loads(called.stdout)
    assert envelope["counts"] == {"rows": CLI_INLINE_CHARS // 50}
    saved = Path(envelope["saved_to"])
    assert saved.parent == Path(env["LODGE_RESULTS_DIR"])
    assert len(json.loads(saved.read_text())["rows"]) == CLI_INLINE_CHARS // 50
    assert CLI_INLINE_CHARS < STDOUT_PREVIEW_CHARS


def _overview(*, types: int = 40, tables: int = 30, long_names: bool = False) -> dict:
    label = "L" * 300 if long_names else ""
    return {
        "project": {"name": "Adventure Works", "description": "Sales and manufacturing. " * 30},
        "branch": {"id": None, "name": "Main"},
        "asset_counts": {"Entities": 651_234, "Data tables": tables, "Documents": 12},
        "entity_types": {
            "total": types,
            "items": [
                {"name": f"type_{n}{label}", "count": 1000 - n} for n in range(min(types, 15))
            ],
        },
        "tables": {
            "total": tables,
            "items": [
                {
                    "id": str(n),
                    "name": f"Sales Order Detail {n}{label}",
                    "rows": 121_317,
                    "columns": 11,
                }
                for n in range(min(tables, 10))
            ],
        },
        "connectors": {"total": 1, "items": [{"name": "SQL Server", "type": "mssql"}]},
    }


@pytest.mark.parametrize("long_names", [False, True])
def test_project_context_block_is_bounded_and_labels_its_preview(long_names: bool) -> None:
    block = render_project_context(_overview(long_names=long_names))

    assert len(block) <= PROJECT_CONTEXT_MAX_CHARS
    assert block.startswith("# Project context")
    assert "get_project_overview" in block
    assert "Adventure Works" in block
    assert "651,234 Entities" in block
    assert "of 40)" in block


def test_project_context_reports_sections_that_could_not_be_read() -> None:
    overview = _overview()
    overview["unavailable_sections"] = {"entity_types": "OperationalError"}

    block = render_project_context(overview)

    assert "Not read in time: entity_types" in block


@pytest.mark.asyncio
async def test_project_context_is_absent_without_the_tool_or_on_refusal() -> None:
    class _Refusing(_NamedTool):
        async def execute(self, tool_input: dict) -> dict:
            return {"error": "Permission denied for this project tool."}

    assert await load_project_context([_NamedTool("query_ontology")]) is None
    assert await load_project_context([_Refusing("get_project_overview")]) is None


def test_system_prompt_carries_the_project_context_only_when_supplied() -> None:
    tools = [_NamedTool("execute_shell"), _NamedTool("get_project_overview")]
    block = render_project_context(_overview())

    with_context = build_system_prompt("Demo", tools, project_context=block)
    without = build_system_prompt("Demo", tools)

    assert block.strip() in with_context
    assert "# Project context" not in without
    assert "`get_project_overview` for what the project holds" in without


def test_runtime_prompt_names_only_the_typed_tools_the_manifest_holds() -> None:
    prompt = build_system_prompt(
        "Demo", [_NamedTool("execute_shell"), _NamedTool("query_ontology")]
    )

    assert "`query_ontology` for records" in prompt
    assert "get_project_overview" not in prompt
    assert "query_project_sql" not in prompt
    assert "tool_search" not in prompt
    assert "persistent sandboxed shell" in prompt


@pytest.mark.asyncio
async def test_project_context_read_has_a_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    import asyncio

    from backend.core.agent import project_context

    class _Slow(_NamedTool):
        async def execute(self, tool_input: dict) -> dict:
            await asyncio.sleep(10)
            return {}

    monkeypatch.setattr(project_context, "PROJECT_CONTEXT_DEADLINE_SECONDS", 0.05)

    assert await load_project_context([_Slow("get_project_overview")]) is None


def test_agent_task_steps_are_not_offered_the_overview_their_evidence_scope_refuses() -> None:
    from backend.modules.managed_pipelines.agent_task_runtime_tools import agent_task_tools

    names = ["get_project_overview", "get_corpus_profile", "query_ontology"]
    names += ["propose_ontology_operation", "control_ontology_operation"]

    manifest = agent_task_tools(
        [_NamedTool(name) for name in names],
        session_factory=lambda: None,
        project_id=uuid.uuid4(),
        user_id=uuid.uuid4(),
        auth_user=None,
    )

    offered = {tool.name() for tool in manifest}
    assert "get_project_overview" not in offered
    assert "get_corpus_profile" in offered
