"""Shell output the model reads: bounded previews and per-command result files.

The host reads files the sandboxed command wrote, so these cover the preview
cut rules, the result listing, and hostile files (links, FIFOs, an oversized
index) as well as the preview surviving model-history bounding.
"""

from __future__ import annotations

import json
import os
import uuid
from pathlib import Path

import pytest

from backend.core.agent.loop.messages import build_tool_history_content
from backend.core.agent.shell_runtime import session as shell_session
from backend.core.agent.shell_runtime.limits import STDOUT_PREVIEW_CHARS
from backend.core.agent.shell_runtime.tool import AgentShellTool

pytestmark = pytest.mark.unit


def test_capability_results_listing_ignores_paths_outside_the_command(tmp_path: Path) -> None:
    workdir = tmp_path / "work"
    results_dir = workdir / ".lodge" / "results" / "command-1"
    results_dir.mkdir(parents=True)
    (workdir / "secret.json").write_text("{}")
    lines = [json.dumps({"capability": "escape", "file": "../../../secret.json"}), "not json"]
    for number in range(shell_session.MAX_LISTED_CAPABILITY_RESULTS + 3):
        name = f"query_ontology-{number}.json"
        (results_dir / name).write_text("{}")
        lines.append(json.dumps({"capability": "query_ontology", "file": name}))
    (results_dir / "index.jsonl").write_text("\n".join(lines) + "\n")

    listed = shell_session.capability_results(results_dir, workdir)

    assert len(listed["capability_results"]) == shell_session.MAX_LISTED_CAPABILITY_RESULTS
    assert listed["capability_results_total"] == shell_session.MAX_LISTED_CAPABILITY_RESULTS + 3
    assert all(entry["capability"] == "query_ontology" for entry in listed["capability_results"])
    assert listed["capability_results_index"].endswith("index.jsonl")


def _results_dir(tmp_path: Path) -> tuple[Path, Path]:
    workdir = tmp_path / "work"
    results_dir = workdir / ".lodge" / "results" / "command-1"
    results_dir.mkdir(parents=True)
    return workdir, results_dir


def test_sandbox_links_never_lead_the_host_outside_the_conversation(tmp_path: Path) -> None:
    # The command can replace any file it wrote with a link to a host file.
    host_secret = tmp_path / "host-secret.txt"
    host_secret.write_text("DATABASE_URL=postgres://secret\n")
    workdir, results_dir = _results_dir(tmp_path)
    stdout_path = workdir / ".lodge" / "stdout-1.txt"
    stdout_path.symlink_to(host_secret)
    (results_dir / "linked.json").symlink_to(host_secret)
    (results_dir / "index.jsonl").write_text(
        json.dumps({"capability": "query_ontology", "file": "linked.json"}) + "\n"
    )

    stdout = shell_session.read_stdout_preview(stdout_path, 20_000, workdir)
    listed = shell_session.capability_results(results_dir, workdir)

    assert stdout is not None and stdout.text == ""
    assert "link or a special file" in (stdout.note or "")
    assert listed == {}


def test_a_linked_results_directory_or_index_is_refused(tmp_path: Path) -> None:
    workdir, results_dir = _results_dir(tmp_path)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "index.jsonl").write_text(json.dumps({"file": "x.json"}) + "\n")
    (results_dir / "index.jsonl").symlink_to(elsewhere / "index.jsonl")
    linked_dir = workdir / ".lodge" / "results" / "command-2"
    linked_dir.symlink_to(elsewhere, target_is_directory=True)

    assert "capability_results_error" in shell_session.capability_results(results_dir, workdir)
    assert "capability_results_error" in shell_session.capability_results(linked_dir, workdir)


def test_a_fifo_stream_file_does_not_block_the_host(tmp_path: Path) -> None:
    workdir, _results = _results_dir(tmp_path)
    stderr_path = workdir / ".lodge" / "stderr-1.txt"
    os.mkfifo(stderr_path)

    preview = shell_session.read_stderr_preview(stderr_path, 4_000, workdir)

    assert preview is not None and preview.text == ""
    assert "link or a special file" in (preview.note or "")


def test_an_oversized_index_is_read_in_bounds_and_says_so(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workdir, results_dir = _results_dir(tmp_path)
    (results_dir / "a.json").write_text("{}")
    line = json.dumps({"capability": "query_ontology", "file": "a.json"}) + "\n"
    (results_dir / "index.jsonl").write_text(line * 100)
    monkeypatch.setattr(shell_session, "MAX_INDEX_READ_BYTES", len(line) * 10 + 7)

    listed = shell_session.capability_results(results_dir, workdir)

    assert len(listed["capability_results"]) == 10
    assert "capability_results_total" not in listed
    assert "read the index" in listed["capability_results_more"]


def test_stream_preview_falls_back_to_a_mid_line_cut_with_a_byte_pointer(tmp_path: Path) -> None:
    path = tmp_path / "stdout.txt"
    path.write_text("x" * 50_000, encoding="utf-8")

    preview = shell_session.read_stdout_preview(path, 20_000, tmp_path)

    assert preview.text == "x" * 20_000
    assert "`tail -c +20001 stdout.txt` continues mid-line" in preview.note
    assert "50,000 bytes" in preview.note


def test_stream_preview_returns_short_output_whole(tmp_path: Path) -> None:
    path = tmp_path / "stdout.txt"
    path.write_text("ok\n", encoding="utf-8")

    preview = shell_session.read_stdout_preview(path, 20_000, tmp_path)

    assert preview.text == "ok\n" and preview.note is None


def test_stderr_preview_keeps_the_tail_from_a_line_start(tmp_path: Path) -> None:
    path = tmp_path / "stderr.txt"
    path.write_text("".join(f"trace {n}\n" for n in range(2_000)) + "Boom", encoding="utf-8")

    preview = shell_session.read_stderr_preview(path, 4_000, tmp_path)

    assert preview.text.startswith("trace ")
    assert preview.text.endswith("Boom")
    assert len(preview.text) <= 4_000
    assert "stderr.txt" in preview.note


def test_full_shell_preview_survives_model_history_bounding() -> None:
    shell = AgentShellTool(conversation_id=uuid.uuid4(), capabilities=[])
    stdout = json.dumps([{"name": f"Customer {n}", "id": n} for n in range(600)], indent=2)
    stdout = stdout[:STDOUT_PREVIEW_CHARS]
    result = {
        "ok": True,
        "returncode": 0,
        "stdout_preview": stdout,
        "stderr_preview": "warning\n" * 400,
        "stdout_complete_path": ".lodge/stdout-1.txt",
        "stderr_complete_path": ".lodge/stderr-1.txt",
    }

    content, report = build_tool_history_content(
        result,
        json.dumps(result),
        is_error=False,
        llm_override=None,
        tool_name="execute_shell",
        tool_budget_tokens=shell.history_token_budget(),
    )

    assert report == {}
    assert json.loads(content)["stdout_preview"] == stdout
