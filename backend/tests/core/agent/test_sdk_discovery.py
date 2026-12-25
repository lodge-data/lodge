"""Execute the staged CLI and verify complete, current SDK discovery."""

from __future__ import annotations

import copy
import json
import os
import re
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

import pytest

from backend.core.agent.contracts import AgentInvocationContext, Tool
from backend.core.agent.shell_runtime.broker import CapabilityBroker
from backend.core.agent.shell_runtime.runtime_files import stage_runtime_files


def _schema(name: str = "control_records") -> dict:
    return {
        "name": name,
        "description": "Manage records. " + "Complete contract guidance. " * 200,
        "parameters": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["read", "update"]},
                "config": {
                    "type": "object",
                    "properties": {"source": {"type": "string", "minLength": 1}},
                    "required": ["source"],
                    "additionalProperties": False,
                },
                **{f"field_{n}": {"type": "string"} for n in range(50)},
            },
            "required": ["action"],
            "additionalProperties": False,
        },
    }


class _CatalogTool(Tool):
    """One catalog entry, as the broker's search index reads it."""

    def __init__(self, schema: dict) -> None:
        self._schema = schema

    def name(self) -> str:
        return self._schema["name"]

    def schema(self) -> dict:
        return self._schema

    async def execute(self, tool_input: dict) -> dict:
        raise AssertionError("discovery must not run a capability")


def _broker(socket_path: Path, schemas: list[dict]) -> CapabilityBroker:
    context = AgentInvocationContext(
        conversation_id=uuid.uuid4(),
        model_id="test-model",
        tool_name="execute_shell",
        tool_call_id="call-1",
        turn_index=1,
        user_id=uuid.uuid4(),
    )
    return CapabilityBroker(
        socket_path=socket_path, tools=[_CatalogTool(s) for s in schemas], context=context
    )


def _cli(
    root: Path, *arguments: str, check: bool = True, socket_path: Path | None = None
) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(root / "runtime/bin/lodge"), *arguments],
        cwd=root / "work",
        env={
            **os.environ,
            "PYTHONPATH": str(root / "runtime/python"),
            "PYTHONDONTWRITEBYTECODE": "1",
            # Listing and help read staged files; only ranked search asks the broker.
            "LODGE_CAPABILITY_SOCKET": str(socket_path or ""),
        },
        check=check,
        capture_output=True,
        text=True,
    )


def test_large_catalog_is_paged_searchable_and_complete(tmp_path: Path) -> None:
    schemas = [_schema(f"control_records_{n:02}") for n in range(58)]
    stage_runtime_files(tmp_path / "runtime", schemas)
    offset = 0
    discovered = []
    while True:
        output = _cli(tmp_path, "tools", "--offset", str(offset)).stdout
        assert len(output) < 3000
        assert "description previews" in output
        discovered.extend(re.findall(r"^(control_records_\d+)\t", output, re.MULTILINE))
        match = re.search(r"More: .* --offset (\d+)", output)
        if match is None:
            break
        assert int(match[1]) > offset
        offset = int(match[1])
    assert discovered == [s["name"] for s in schemas]
    exact = json.loads(_cli(tmp_path, "tools", "--full").stdout)
    assert [row["name"] for row in exact] == discovered
    assert exact[0]["description"] == schemas[0]["description"]
    assert "field_49" in exact[0]["signature"]
    # Search still sees the complete description, not only its visible preview.
    schemas[0]["description"] += " hidden_search_term"
    stage_runtime_files(tmp_path / "runtime", schemas)
    with tempfile.TemporaryDirectory(prefix="lodge-") as short_dir:
        socket_path = Path(short_dir) / "broker.sock"
        with _broker(socket_path, schemas):
            found = _cli(tmp_path, "tools", "hidden_search_term", socket_path=socket_path).stdout
            unmatched = _cli(tmp_path, "tools", "qqzzxx", socket_path=socket_path).stdout
    assert "control_records_00\t" in found
    assert "1 of 1 matches" in found
    # A term nothing contains is answered with suggestions that say so.
    assert "No capability matched" in unmatched
    assert "matches" not in unmatched


def test_targeted_help_keeps_exact_nested_constraints_and_full_escape_hatches(
    tmp_path: Path,
) -> None:
    schema = _schema()
    stage_runtime_files(tmp_path / "runtime", [schema])
    overview = _cli(tmp_path, "help", schema["name"]).stdout
    assert len(overview) < 3000
    assert "Help overview" in overview
    assert "from lodge_agent import control_records" in overview
    assert "field_49" in overview
    selected = json.loads(
        _cli(tmp_path, "help", schema["name"], "--fields", "config", "action").stdout
    )
    assert selected["selected_fields"] == {
        k: schema["parameters"]["properties"][k] for k in ("config", "action")
    }
    assert selected["required"] == ["action"]
    assert (
        json.loads(_cli(tmp_path, "help", schema["name"], "--fields", "config,action").stdout)
        == selected
    )
    assert json.loads(_cli(tmp_path, "help", schema["name"], "--full").stdout) == schema
    python_help = _cli(tmp_path, "help", schema["name"], "--python").stdout
    assert "Complete contract guidance. " * 199 in python_help
    assert "field_49: str = UNSET" in python_help
    saved = tmp_path / "work/.lodge/help/control_records.json.txt"
    assert saved.read_text() == python_help


def test_large_selected_field_is_saved_without_losing_content(tmp_path: Path) -> None:
    schema = _schema()
    schema["parameters"]["properties"]["config"]["description"] = "evidence" * 2000
    stage_runtime_files(tmp_path / "runtime", [schema])
    envelope = json.loads(_cli(tmp_path, "help", schema["name"], "--fields", "config").stdout)
    saved = json.loads((tmp_path / "work" / envelope["saved_to"]).read_text())
    assert saved["selected_fields"]["config"] == schema["parameters"]["properties"]["config"]


@pytest.mark.parametrize(
    "arguments",
    [
        ("tools", "--offset", "-1"),
        ("tools", "--limit", "0"),
        ("help", "../../capabilities", "--full"),
        ("help", "control_records", "--fields", "unknown"),
    ],
)
def test_discovery_rejects_invalid_requests(tmp_path: Path, arguments: tuple[str, ...]) -> None:
    stage_runtime_files(tmp_path / "runtime", [_schema()])
    result = _cli(tmp_path, *arguments, check=False)
    assert result.returncode != 0
    assert result.stderr


def test_help_rejects_a_forged_schema_file_outside_the_generated_surface(tmp_path: Path) -> None:
    stage_runtime_files(tmp_path / "runtime", [_schema()])
    forged = tmp_path / "work/.lodge/capabilities/forged_tool.json"
    forged.write_text(json.dumps(_schema("forged_tool")))
    result = _cli(tmp_path, "help", "forged_tool", "--full", check=False)
    assert result.returncode == 1
    assert "unknown Lodge capability" in result.stderr
    assert result.stdout == ""


def test_staging_reuses_unchanged_files_but_repairs_edits_and_refreshes_schemas(
    tmp_path: Path,
) -> None:
    runtime = tmp_path / "runtime"
    schema = _schema()
    version = stage_runtime_files(runtime, [schema, _schema("retired_tool")])
    tracked = [path for path in tmp_path.rglob("*") if path.is_file()]
    before = {p: p.stat().st_mtime_ns for p in tracked}
    assert stage_runtime_files(runtime, [schema, _schema("retired_tool")]) == version
    assert {p: p.stat().st_mtime_ns for p in tracked} == before
    generated = runtime / "python/lodge_agent/_generated.py"
    generated.write_text("raise RuntimeError('tampered')")
    stage_runtime_files(runtime, [schema, _schema("retired_tool")])
    assert "tampered" not in generated.read_text()
    changed = copy.deepcopy(schema)
    changed["parameters"]["properties"]["new_argument"] = {"type": "integer"}
    new_version = stage_runtime_files(runtime, [changed])
    assert new_version != version
    assert (tmp_path / "work/.lodge/sdk-version").read_text().strip() == new_version
    assert not (tmp_path / "work/.lodge/capabilities/retired_tool.json").exists()
    assert "new_argument: int" in _cli(tmp_path, "help", changed["name"], "--python").stdout
    assert "retired_tool" not in _cli(tmp_path, "tools", "--full").stdout
    assert json.loads(_cli(tmp_path, "help", changed["name"], "--full").stdout) == changed
