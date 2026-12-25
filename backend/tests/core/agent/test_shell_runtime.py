from __future__ import annotations

import asyncio
import dataclasses
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import uuid
from pathlib import Path

import pytest

from backend.core.agent.contracts import AgentInvocationContext, Tool
from backend.core.agent.loop.tool_branch_scope import ToolBranchScope
from backend.core.agent.permissions import ToolPreview
from backend.core.agent.registry import ToolRegistry
from backend.core.agent.shell_runtime import session as shell_session
from backend.core.agent.shell_runtime.broker import CapabilityBroker, capability_socket_path
from backend.core.agent.shell_runtime.runtime_files import stage_runtime_files
from backend.core.agent.shell_runtime.sdk_codegen import render_capability_module
from backend.core.agent.shell_runtime.tool import AgentShellTool, staged_inputs_note
from backend.core.agent.workflow_automation.tool_control_run_mixin import (
    MAX_WAIT_FOR_RUN_SECONDS,
)
from backend.core.ontology.branch_scope import (
    current_project_branch_id,
    pin_project_branch,
    selected_branch_scope,
)
from backend.core.sandbox.os_launch import RUNNER_JOBS_DIR_ENV, RUNNER_SOCKET_ENV
from backend.core.sandbox.runner_service import SandboxRunnerHandler, SandboxRunnerServer


class _EchoTool(Tool):
    def name(self) -> str:
        return "echo_records"

    def schema(self) -> dict:
        return {
            "name": self.name(),
            "description": "Return the supplied records without changing project state.",
            "parameters": {
                "type": "object",
                "properties": {"records": {"type": "array"}},
                "required": ["records"],
            },
        }

    async def execute(self, tool_input: dict) -> dict:
        return {"records": tool_input["records"]}

    def is_read_only(self) -> bool:
        return True


class _MutationTool(Tool):
    def name(self) -> str:
        return "write_record"

    def schema(self) -> dict:
        return {
            "name": self.name(),
            "description": "Write one governed record.",
            "parameters": {
                "type": "object",
                "properties": {"name": {"type": "string"}},
                "required": ["name"],
            },
        }

    async def execute(self, tool_input: dict) -> dict:
        return {"written": tool_input["name"]}

    def mutation_kind(self, tool_input: dict) -> str:
        return "record_write"

    def preview(self, tool_input: dict) -> ToolPreview:
        name = str(tool_input.get("name") or "")
        return ToolPreview(summary=f"Write {name}", subject=f"record:{name}")


class _TypedTool(Tool):
    def name(self) -> str:
        return "typed_lookup"

    def schema(self) -> dict:
        return {
            "name": self.name(),
            "description": "Look up records through the typed SDK.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Search text."},
                    "limit": {"type": "integer", "description": "Maximum rows."},
                    "mode": {"type": "string", "enum": ["fast", "full"]},
                },
                "required": ["query"],
            },
        }

    async def execute(self, tool_input: dict) -> dict:
        if tool_input["query"] == "fail":
            return {"error": "typed lookup failed"}
        return {"arguments": tool_input}

    def is_read_only(self) -> bool:
        return True


class _VisionTool(_EchoTool):
    def name(self) -> str:
        return "inspect_image"

    async def execute(self, tool_input: dict) -> dict:
        return {
            "summary": "inspected",
            "_vision_caption": "Inspect this observed scene.",
            "_vision_images": ["data:image/png;base64,dGVzdA=="],
        }


class _BranchCheckoutTool(_EchoTool):
    def __init__(self, branch_id: uuid.UUID) -> None:
        self.branch_id = branch_id

    def name(self) -> str:
        return "control_project_branch"

    async def execute(self, tool_input: dict) -> dict:
        pin_project_branch(self.branch_id)
        return {
            "checked_out": True,
            "project_id": str(uuid.uuid4()),
            "conversation_id": str(uuid.uuid4()),
            "branch": {"id": str(self.branch_id)},
        }


def _context(*, mode: str = "auto", tool_call_id: str = "call-1") -> AgentInvocationContext:
    return AgentInvocationContext(
        conversation_id=uuid.uuid4(),
        model_id="test-model",
        tool_name="execute_shell",
        tool_call_id=tool_call_id,
        turn_index=1,
        user_id=uuid.uuid4(),
        permission_mode=mode,
    )


def test_shell_workdir_initializes_shared_workbench_directories(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LODGE_AGENT_SESSION_ROOT", str(tmp_path / "sessions"))

    workdir = shell_session.shell_workdir(uuid.uuid4(), str(uuid.uuid4()))

    assert (workdir / "inputs").is_dir()
    assert (workdir / "outputs").is_dir()


def test_shell_deadline_leaves_room_for_nested_runtime_diagnostics() -> None:
    assert shell_session.WALL_CLOCK_SECONDS > MAX_WAIT_FOR_RUN_SECONDS


def test_shell_preserves_independent_stdout_and_stderr_previews(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workdir = tmp_path / "session" / "work"
    monkeypatch.setattr(shell_session, "shell_workdir", lambda *_args: workdir)
    observed: dict[str, object] = {}

    def fake_run(args: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        observed.update(kwargs)
        stdout_path = Path(args[args.index("--stdout-file") + 1])
        stderr_path = Path(args[args.index("--stderr-file") + 1])
        stdout_path.parent.mkdir(parents=True, exist_ok=True)
        stdout_path.write_text("".join(f"row {n:05d}\n" for n in range(3_000)), encoding="utf-8")
        stderr_path.write_text("e" * 6_000 + "\nfinal failure", encoding="utf-8")
        return subprocess.CompletedProcess(args, 1, stdout='{"returncode": 1}', stderr="")

    monkeypatch.setattr(shell_session.os_launch, "run_sandboxed_subprocess", fake_run)

    result = shell_session.execute_command(
        conversation_id=uuid.uuid4(),
        branch_namespace="main",
        command="false",
        schemas=[],
        socket_path=tmp_path / "broker.sock",
        timeout_seconds=10,
    )

    assert result["ok"] is False
    assert re.fullmatch(r"[0-9a-f]{64}", result["sdk_version"])
    # 3,000 ten-character lines: the head stops at the last whole line.
    assert len(result["stdout_preview"]) == 20_000
    assert result["stdout_preview"].endswith("row 01999\n")
    stdout_path = result["stdout_complete_path"]
    assert f"`tail -n +2001 {stdout_path}` continues at line 2,001" in result["stdout_preview_note"]
    assert len(result["stderr_preview"]) <= shell_session.STDERR_PREVIEW_CHARS
    assert result["stderr_preview"].endswith("final failure")
    assert result["stderr_complete_path"] in result["stderr_preview_note"]
    assert result["stdout_preview_only"] is True
    assert result["stderr_preview_only"] is True
    assert result["stderr_preview_from"] == "tail"
    assert observed["tmp_dir"] == workdir / ".tmp"


def test_capability_socket_is_reachable_by_the_jobs_group_only() -> None:
    # A package-backed shell job runs as a capability-dropped jailed root that
    # reaches the broker through the shared jobs gid. A 0600 socket made every
    # Lodge call in such a session fail with EACCES after the first install.
    socket_path = capability_socket_path()
    with CapabilityBroker(socket_path=socket_path, tools=[_EchoTool()], context=_context()):
        mode = socket_path.stat().st_mode & 0o777
    assert mode == 0o660


def test_generated_cli_discovers_describes_and_calls_capabilities(tmp_path: Path) -> None:
    tool = _EchoTool()
    root = tmp_path / "session"
    runner_dir = root / "shell"
    (root / "work").mkdir(parents=True)
    stage_runtime_files(runner_dir, [tool.schema()])
    socket_path = capability_socket_path()
    env = {
        **os.environ,
        "LODGE_CAPABILITY_SOCKET": str(socket_path),
        "PYTHONPATH": str(runner_dir / "python"),
    }
    with CapabilityBroker(socket_path=socket_path, tools=[tool], context=_context()):
        listed = subprocess.run(
            [sys.executable, str(runner_dir / "bin" / "lodge"), "tools", "records"],
            check=True,
            capture_output=True,
            text=True,
            env=env,
        )
        described = subprocess.run(
            [sys.executable, str(runner_dir / "bin" / "lodge"), "help", tool.name()],
            check=True,
            capture_output=True,
            text=True,
            env=env,
        )
        called = subprocess.run(
            [
                sys.executable,
                str(runner_dir / "bin" / "lodge"),
                "call",
                tool.name(),
                "--json",
                '{"records":[{"id":1},{"id":2}]}',
            ],
            check=True,
            capture_output=True,
            text=True,
            env=env,
        )

    assert f"{tool.name()}\t" in listed.stdout
    assert "echo_records(*, records: list[Any]) -> Any" in described.stdout
    assert "records: list[Any]; required" in described.stdout
    assert "Full JSON schema: .lodge/capabilities/echo_records.json" in described.stdout
    assert json.loads(called.stdout) == {"records": [{"id": 1}, {"id": 2}]}
    catalog = json.loads((root / "work" / ".lodge" / "capabilities.json").read_text())
    assert catalog == [tool.schema()]
    schema = json.loads(
        (root / "work" / ".lodge" / "capabilities" / "echo_records.json").read_text()
    )
    assert schema == tool.schema()


def test_generated_python_sdk_exposes_exact_signature_and_fails_loudly(tmp_path: Path) -> None:
    tool = _TypedTool()
    root = tmp_path / "session"
    runner_dir = root / "shell"
    workdir = root / "work"
    workdir.mkdir(parents=True)
    stage_runtime_files(runner_dir, [tool.schema()])
    socket_path = capability_socket_path()
    env = {
        **os.environ,
        "LODGE_CAPABILITY_SOCKET": str(socket_path),
        "PYTHONPATH": str(runner_dir / "python"),
    }

    described = subprocess.run(
        [sys.executable, str(runner_dir / "bin" / "lodge"), "help", tool.name()],
        check=True,
        capture_output=True,
        text=True,
        cwd=workdir,
        env=env,
    )
    assert "from lodge_agent import typed_lookup" in described.stdout
    assert "typed_lookup(*, query: str, limit: int = UNSET" in described.stdout
    assert "mode: Literal['fast', 'full'] = UNSET" in described.stdout

    with CapabilityBroker(socket_path=socket_path, tools=[tool], context=_context()):
        called = subprocess.run(
            [
                sys.executable,
                "-c",
                (
                    "import json; from lodge_agent import typed_lookup; "
                    "print(json.dumps(typed_lookup(query='team', limit=5)))"
                ),
            ],
            check=True,
            capture_output=True,
            text=True,
            cwd=workdir,
            env=env,
        )
        failed = subprocess.run(
            [
                sys.executable,
                "-c",
                "from lodge_agent import typed_lookup; typed_lookup(query='fail')",
            ],
            check=False,
            capture_output=True,
            text=True,
            cwd=workdir,
            env=env,
        )

    assert json.loads(called.stdout) == {"arguments": {"limit": 5, "query": "team"}}
    assert failed.returncode != 0
    assert "LodgeError: typed lookup failed" in failed.stderr


def test_generated_sdk_avoids_module_symbol_collisions_and_invalid_literals() -> None:
    source = render_capability_module(
        [
            {
                "name": "Literal",
                "parameters": {
                    "type": "object",
                    "properties": {"value": {"enum": [float("inf")]}},
                },
            },
            {
                "name": "typed-enum",
                "parameters": {
                    "type": "object",
                    "properties": {"mode": {"enum": ["fast", "full"]}},
                },
            },
        ]
    )

    assert "def Literal_2(*, value: Any = UNSET)" in source
    assert "def typed_enum(*, mode: Literal['fast', 'full'] = UNSET)" in source
    compile(source, "<generated-sdk>", "exec")


def test_broker_enforces_plan_mode_for_nested_mutations(tmp_path: Path) -> None:
    tool = _MutationTool()
    socket_path = tmp_path / "capability.sock"
    broker = CapabilityBroker(socket_path=socket_path, tools=[tool], context=_context(mode="plan"))

    with pytest.raises(PermissionError, match="plan mode"):
        broker._dispatch({"action": "call", "name": tool.name(), "arguments": {"name": "unsafe"}})


class _RecordedMutationTool(_MutationTool):
    def __init__(self) -> None:
        self.executed: list[str] = []

    async def execute(self, tool_input: dict) -> dict:
        self.executed.append(tool_input["name"])
        return await super().execute(tool_input)


def test_broker_records_a_nested_mutation_before_it_runs(tmp_path: Path) -> None:
    """A sandboxed SDK call is a change like any other: the run's write-ahead
    record sees it before it happens, and a read is not recorded."""
    write, read = _RecordedMutationTool(), _EchoTool()
    recorded: list[tuple[str, str, list[str]]] = []

    def recorder(tool_name: str, mutation_kind: str) -> None:
        recorded.append((tool_name, mutation_kind, list(write.executed)))

    context = dataclasses.replace(_context(), mutation_recorder=recorder)
    broker = CapabilityBroker(
        socket_path=tmp_path / "capability.sock", tools=[write, read], context=context
    )

    broker._dispatch({"action": "call", "name": write.name(), "arguments": {"name": "a"}})
    broker._dispatch({"action": "call", "name": read.name(), "arguments": {"records": []}})

    assert recorded == [("write_record", "record_write", [])]
    assert write.executed == ["a"]
    assert write._invocation_context.mutation_recorder is recorder


def test_broker_refuses_a_nested_mutation_it_could_not_record(tmp_path: Path) -> None:
    def recorder(tool_name: str, mutation_kind: str) -> None:
        raise RuntimeError("database unavailable")

    tool = _RecordedMutationTool()
    context = dataclasses.replace(_context(), mutation_recorder=recorder)
    broker = CapabilityBroker(
        socket_path=tmp_path / "capability.sock", tools=[tool], context=context
    )

    with pytest.raises(PermissionError, match="could not be recorded"):
        broker._dispatch({"action": "call", "name": tool.name(), "arguments": {"name": "a"}})
    assert tool.executed == []


def test_broker_assigns_lineage_safe_unique_nested_call_ids(tmp_path: Path) -> None:
    tool = _EchoTool()
    context = _context(tool_call_id="call:with unsafe spaces")
    broker = CapabilityBroker(
        socket_path=tmp_path / "capability.sock", tools=[tool], context=context
    )

    broker._dispatch({"action": "call", "name": tool.name(), "arguments": {"records": []}})
    first = tool._invocation_context.tool_call_id
    broker._dispatch({"action": "call", "name": tool.name(), "arguments": {"records": []}})
    second = tool._invocation_context.tool_call_id

    assert first is not None and re.fullmatch(r"[A-Za-z0-9_-]+", first)
    assert second is not None and re.fullmatch(r"[A-Za-z0-9_-]+", second)
    assert first != second


def test_broker_adopts_branch_checkout_for_later_capability_calls(tmp_path: Path) -> None:
    branch_id = uuid.uuid4()
    tool = _BranchCheckoutTool(branch_id)
    with selected_branch_scope(None):
        broker = CapabilityBroker(
            socket_path=tmp_path / "capability.sock", tools=[tool], context=_context()
        )
        result = broker._dispatch({"action": "call", "name": tool.name(), "arguments": {}})

    assert broker.branch_id == branch_id
    assert broker.checkout_result == result


def test_capability_socket_uses_remote_runner_shared_jobs_volume(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(RUNNER_SOCKET_ENV, "/run/lodge-sandbox/sandbox.sock")
    monkeypatch.setenv(RUNNER_JOBS_DIR_ENV, str(tmp_path))

    socket_path = capability_socket_path()

    assert socket_path.parent == tmp_path
    assert socket_path.name.startswith("lge-")
    assert socket_path.suffix == ".sock"


@pytest.mark.asyncio
async def test_shell_calls_capability_through_remote_runner(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runner_root = Path(tempfile.mkdtemp(prefix="lrt", dir="/tmp"))
    jobs_dir = runner_root / "jobs"
    jobs_dir.mkdir()
    runner_socket = runner_root / "runner.sock"
    monkeypatch.setenv(RUNNER_SOCKET_ENV, str(runner_socket))
    monkeypatch.setenv(RUNNER_JOBS_DIR_ENV, str(jobs_dir))
    conversation_workdir = tmp_path / "session" / "work"

    def allocate_workdir(_conversation_id: uuid.UUID, namespace: str) -> Path:
        workdir = conversation_workdir
        (workdir / "inputs").mkdir(parents=True, exist_ok=True)
        (workdir / "outputs").mkdir(parents=True, exist_ok=True)
        return workdir

    monkeypatch.setattr(shell_session, "branch_session_workdir", allocate_workdir)

    server = SandboxRunnerServer(str(runner_socket), SandboxRunnerHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    branch_id = uuid.uuid4()

    def stage_inputs(workdir: Path) -> list[dict]:
        inputs = workdir / "inputs"
        inputs.mkdir(parents=True, exist_ok=True)
        (inputs / "evidence.txt").write_text("governed evidence", encoding="utf-8")
        return [{"path": "inputs/evidence.txt", "size_bytes": 17}]

    try:
        shell = AgentShellTool(
            conversation_id=uuid.uuid4(),
            capabilities=[_BranchCheckoutTool(branch_id), _VisionTool()],
            input_stager=stage_inputs,
        )
        shell.set_invocation_context(_context())

        with selected_branch_scope(None):
            result = await shell.execute(
                {
                    "command": "lodge call control_project_branch --json '{}' && touch main-only",
                    "timeout_seconds": 10,
                }
            )
            selected_branch_id = current_project_branch_id()
            branch_result = await shell.execute(
                {
                    "command": "test -e main-only && cat inputs/evidence.txt && touch branch-only",
                    "timeout_seconds": 10,
                }
            )
            vision_result = await shell.execute(
                {
                    "command": "lodge call inspect_image --json '{}'",
                    "timeout_seconds": 10,
                }
            )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
        shutil.rmtree(runner_root, ignore_errors=True)

    assert result["ok"] is True
    assert result["returncode"] == 0
    assert json.loads(result["stdout_preview"])["checked_out"] is True
    assert result["checked_out"] is True
    assert result["branch"] == {"id": str(branch_id)}
    assert selected_branch_id == branch_id
    assert branch_result["ok"] is True, branch_result
    assert branch_result["stdout_preview"] == "governed evidence"
    assert branch_result["staged_inputs"] == [{"path": "inputs/evidence.txt", "size_bytes": 17}]
    assert "data:image" not in vision_result["stdout_preview"]
    assert json.loads(vision_result["stdout_preview"])["vision_images_relayed"] == 1
    assert vision_result["_vision_images"] == ["data:image/png;base64,dGVzdA=="]
    assert vision_result["_vision_caption"] == "Inspect this observed scene."
    assert (conversation_workdir / "main-only").is_file()
    assert (conversation_workdir / "branch-only").is_file()


def test_agent_loop_adopts_checkout_relayed_by_shell() -> None:
    branch_id = uuid.uuid4()
    scope = ToolBranchScope(branch_id=None)

    scope.observe_result(
        "execute_shell",
        {"checked_out": True, "branch": {"id": str(branch_id)}},
    )

    assert scope.branch_id == branch_id


@pytest.mark.asyncio
async def test_cancelled_shell_terminates_remote_command(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runner_root = Path(tempfile.mkdtemp(prefix="lrt", dir="/tmp"))
    jobs_dir = runner_root / "jobs"
    jobs_dir.mkdir()
    runner_socket = runner_root / "runner.sock"
    monkeypatch.setenv(RUNNER_SOCKET_ENV, str(runner_socket))
    monkeypatch.setenv(RUNNER_JOBS_DIR_ENV, str(jobs_dir))
    conversation_workdir = tmp_path / "session" / "work"

    def allocate_workdir(_conversation_id: uuid.UUID, namespace: str) -> Path:
        workdir = conversation_workdir
        (workdir / "inputs").mkdir(parents=True, exist_ok=True)
        (workdir / "outputs").mkdir(parents=True, exist_ok=True)
        return workdir

    monkeypatch.setattr(shell_session, "branch_session_workdir", allocate_workdir)

    server = SandboxRunnerServer(str(runner_socket), SandboxRunnerHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        shell = AgentShellTool(conversation_id=uuid.uuid4(), capabilities=[])
        shell.set_invocation_context(_context())
        execution = asyncio.create_task(
            shell.execute({"command": "sleep 30; touch survived", "timeout_seconds": 30})
        )
        await asyncio.sleep(0.2)
        execution.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(execution, timeout=3)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
        shutil.rmtree(runner_root, ignore_errors=True)

    assert not (conversation_workdir / "survived").exists()


def test_shell_manifest_defers_unlisted_domain_schemas_behind_tool_search() -> None:
    registry = ToolRegistry()
    domain_tool = _EchoTool()
    registry.register_query(domain_tool)
    shell = AgentShellTool(conversation_id=uuid.uuid4(), capabilities=registry.all_tools)

    manifest = registry.shell_manifest(shell)

    assert [tool.name() for tool in manifest] == [
        "execute_shell",
        "tool_search",
        domain_tool.name(),
    ]
    assert manifest[2].__class__.__name__ == "DeferredTool"
    assert shell.capability_names == (domain_tool.name(),)


def test_shell_manifest_can_remove_model_side_goal_creation() -> None:
    class NamedTool(_EchoTool):
        def __init__(self, name: str) -> None:
            self._name = name

        def name(self) -> str:
            return self._name

    registry = ToolRegistry()
    registry.register_core(NamedTool("get_goal"))
    registry.register_core(NamedTool("create_goal"))
    registry.register_core(NamedTool("update_goal"))
    shell_capabilities = [tool for tool in registry.all_tools if tool.name() != "create_goal"]
    shell = AgentShellTool(
        conversation_id=uuid.uuid4(),
        capabilities=shell_capabilities,
    )

    manifest = registry.shell_manifest(shell, allow_goal_creation=False)

    names = {tool.name() for tool in manifest}
    assert "get_goal" in names
    assert "update_goal" in names
    assert "create_goal" not in names
    assert "create_goal" not in shell.capability_names


def test_shell_manifest_hides_goal_state_when_no_goal_is_active() -> None:
    class NamedTool(_EchoTool):
        def __init__(self, name: str) -> None:
            self._name = name

        def name(self) -> str:
            return self._name

    registry = ToolRegistry()
    registry.register_core(NamedTool("get_goal"))
    registry.register_core(NamedTool("update_goal"))
    registry.register_core(NamedTool("update_plan"))
    shell_capabilities = [
        tool for tool in registry.all_tools if tool.name() not in {"get_goal", "update_goal"}
    ]
    shell = AgentShellTool(conversation_id=uuid.uuid4(), capabilities=shell_capabilities)

    manifest = registry.shell_manifest(shell, goal_tools_visible=False)

    names = {tool.name() for tool in manifest}
    assert "update_plan" in names
    assert "get_goal" not in names
    assert "update_goal" not in names
    assert "get_goal" not in shell.capability_names
    assert "update_goal" not in shell.capability_names


def test_shell_tool_exposes_one_small_model_contract() -> None:
    shell = AgentShellTool(conversation_id=uuid.uuid4(), capabilities=[_EchoTool()])
    schema = shell.schema()

    assert schema["name"] == "execute_shell"
    assert set(schema["parameters"]["properties"]) == {
        "command",
        "timeout_seconds",
    }
    assert schema["parameters"]["required"] == ["command"]
    assert "lodge tools" in schema["description"]
    assert "from `lodge_agent`" in schema["description"]
    assert "/tmp` persist" in schema["description"]
    # The vision read path must be taught in the always-in-context
    # description: an agent holding a staged image it needs to LOOK at
    # has no other reliable way to discover inspect_file.
    assert "inspect_file" in schema["description"]
    assert "inputs/" in schema["description"]


def test_staged_inputs_note_names_the_first_renderable_file() -> None:
    note = staged_inputs_note(
        [
            {"path": "inputs/notes.txt", "size_bytes": 10},
            {"path": "inputs/IMG_3867.PNG", "size_bytes": 263527},
            {"path": "inputs/spec.pdf", "size_bytes": 5000},
        ]
    )
    assert note is not None
    assert "inputs/IMG_3867.PNG" in note
    # The embedded command must survive verbatim pasting: the shell word
    # after --json must parse as the exact inspect_file JSON payload.
    command = note.split("`", 1)[1].split("`", 1)[0]
    words = shlex.split(command)
    assert words[:2] == ["python", "-c"]
    assert "run_python(action='inspect_file', path='inputs/IMG_3867.PNG')" in words[2]


def test_staged_inputs_note_escapes_hostile_filenames() -> None:
    hostile = "inputs/x'; rm -rf . ;'.png"
    note = staged_inputs_note([{"path": hostile, "size_bytes": 10}])
    assert note is not None
    command = note.split("`", 1)[1].split("`", 1)[0]
    words = shlex.split(command)
    assert words[:2] == ["python", "-c"]
    # The generated source stays one shell word after ``python -c``; hostile
    # quotes and semicolons remain inside the Python string literal.
    assert len(words) == 3
    assert repr(hostile) in words[2]


def test_staged_inputs_note_absent_for_text_only_attachments() -> None:
    assert (
        staged_inputs_note(
            [
                {"path": "inputs/data.csv", "size_bytes": 10},
                {"path": "inputs/notes.txt", "size_bytes": 10},
            ]
        )
        is None
    )
    assert staged_inputs_note([]) is None
    assert staged_inputs_note([{"size_bytes": 10}]) is None
