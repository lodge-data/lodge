"""Lossless continuation coverage for long ``run_python`` text results."""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import backend.core.agent.run_python.tool as tool_module
from backend.core.agent.loop.messages import (
    build_tool_history_content,
    split_tool_result_payload,
)
from backend.core.agent.run_python.session_executor import SessionRunResult
from backend.core.agent.run_python.text_pages import (
    MAX_TEXT_PAGE_CHARS,
    TEXT_PAGE_CHARS,
    attach_stdout_continuation,
    read_text_page,
)
from backend.core.agent.run_python.tool import RunPythonTool
from backend.core.agent.run_python.tool_schema import run_python_schema

pytestmark = pytest.mark.unit


@pytest.fixture
def workdir(tmp_path: Path) -> Path:
    work = tmp_path / "session" / "work"
    (work / "inputs").mkdir(parents=True)
    (work / "outputs").mkdir(parents=True)
    return work


def test_long_stdout_is_pageable_without_changing_operator_payload(workdir: Path) -> None:
    stdout = "".join(f"{index:04d}|packet-{index}|\n" for index in range(450))
    payload = {"ok": True, "stdout": stdout, "message": "Code ran successfully."}

    attach_stdout_continuation(
        payload,
        workdir=workdir,
        stdout=stdout,
        tool_call_id="call-long-output",
        capture_complete=True,
    )

    assert payload["stdout"] == stdout
    ui_result, llm_override = split_tool_result_payload(payload)
    assert ui_result["stdout"] == stdout
    assert llm_override is not None

    history, report = build_tool_history_content(
        payload,
        json.dumps(payload),
        is_error=False,
        llm_override=llm_override,
        tool_name="run_python",
        tool_call_id="call-long-output",
    )
    first_page = json.loads(history.split("\n\nAgent runtime provenance:", 1)[0])
    assert report == {}
    assert first_page["stdout"] == stdout[:TEXT_PAGE_CHARS]
    assert first_page["stdout_page"] == {
        "total": len(stdout),
        "offset": 0,
        "returned": TEXT_PAGE_CHARS,
        "next_offset": TEXT_PAGE_CHARS,
    }

    assembled = first_page["stdout"]
    call = first_page["continue_with"]["input"]
    while call:
        page = read_text_page(workdir, call)
        assembled += page["text"]
        continuation = page.get("continue_with")
        call = continuation["input"] if continuation else None

    assert assembled == stdout


def test_model_continuation_stays_within_history_budget_for_large_file_lists(
    workdir: Path,
) -> None:
    stdout = "x" * (TEXT_PAGE_CHARS + 100)
    files = [
        {"path": f"outputs/{'very-long-' * 100}{index}.txt", "size_bytes": 10}
        for index in range(200)
    ]
    full_error = "error " * 2_000
    payload = {
        "ok": True,
        "stdout": stdout,
        "error": full_error,
        "files_created": files,
        "files_changed": files,
        "staged_inputs": files,
        "hosts_fetched": ["host-" + "x" * 1_000] * 200,
    }

    attach_stdout_continuation(
        payload,
        workdir=workdir,
        stdout=stdout,
        tool_call_id="call-many-files",
        capture_complete=True,
    )

    summary = payload["_llm_summary"]
    assert len(summary) < 4_000
    decoded = json.loads(summary)
    assert decoded["files_created_total"] == 200
    metadata_text = ""
    metadata_call = decoded["run_metadata_continue_with"]["input"]
    while metadata_call:
        metadata_page = read_text_page(workdir, metadata_call)
        metadata_text += metadata_page["text"]
        continuation = metadata_page.get("continue_with")
        metadata_call = continuation["input"] if continuation else None
    assert json.loads(metadata_text)["files_created"] == files
    error_text = decoded["error"]
    error_call = decoded["error_continue_with"]["input"]
    while error_call:
        error_page = read_text_page(workdir, error_call)
        error_text += error_page["text"]
        continuation = error_page.get("continue_with")
        error_call = continuation["input"] if continuation else None
    assert error_text == full_error
    history, _report = build_tool_history_content(
        payload,
        json.dumps(payload),
        is_error=False,
        llm_override=summary,
        tool_name="run_python",
        tool_call_id="call-many-files",
    )
    assert "chars truncated" not in history
    json.loads(history.split("\n\nAgent runtime provenance:", 1)[0])


def test_run_action_attaches_continuation_to_real_tool_result(
    workdir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stdout = "packet\n" * 600

    class _Broker:
        hosts_fetched: tuple[str, ...] = ()

        def __init__(self, **_kwargs: Any) -> None:
            pass

        def __enter__(self) -> _Broker:
            return self

        def __exit__(self, *_args: Any) -> None:
            pass

    monkeypatch.setattr(tool_module, "session_workdir", lambda _conversation_id: workdir)
    monkeypatch.setattr(tool_module, "EgressBroker", _Broker)
    monkeypatch.setattr(tool_module, "project_egress_allowlist", lambda *_args: [])
    monkeypatch.setattr(
        tool_module,
        "run_session_code",
        lambda *_args, **_kwargs: SessionRunResult(
            ok=True,
            stdout=stdout,
            stderr="",
            stdout_truncated=False,
            error=None,
            files_created=[],
            files_changed=[],
        ),
    )
    tool = RunPythonTool.__new__(RunPythonTool)
    tool._conversation_id = uuid.uuid4()
    tool._project_id = uuid.uuid4()
    tool._session_factory = object()
    tool._invocation_context = SimpleNamespace(
        tool_call_id="call-wired-run", permission_mode="approve"
    )
    monkeypatch.setattr(tool, "stage_conversation_inputs", lambda _workdir: [])

    result = tool._run({"code": "print('unused by stub')"})

    assert result["stdout"] == stdout
    summary = json.loads(result["_llm_summary"])
    assert summary["continue_with"]["input"]["action"] == "read_text"
    assert summary["stdout_capture_complete"] is True


def test_schema_advertises_bounded_text_continuation() -> None:
    schema = run_python_schema(max_stage_query_rows=100)
    actions = schema["parameters"]["properties"]["action"]["enum"]

    assert "read_text" in actions
    assert schema["parameters"]["properties"]["text_limit"]["maximum"] == 3_000


def test_read_text_pages_unicode_session_file_without_gaps(workdir: Path) -> None:
    text = "\n".join(f"{index}: café — packet" for index in range(400))
    path = workdir / "outputs" / "remaining_packets.txt"
    path.write_text(text, encoding="utf-8")

    assembled = ""
    call: dict | None = {
        "action": "read_text",
        "path": "outputs/remaining_packets.txt",
        "text_offset": 0,
        "text_limit": 701,
    }
    offsets: list[int] = []
    while call:
        page = read_text_page(workdir, call)
        offsets.append(page["page"]["offset"])
        assembled += page["text"]
        continuation = page.get("continue_with")
        call = continuation["input"] if continuation else None

    assert offsets == list(range(0, len(text), 701))
    assert assembled == text


def test_run_python_dispatches_read_text_action(
    workdir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (workdir / "outputs" / "packets.txt").write_text("abcdef", encoding="utf-8")
    monkeypatch.setattr(tool_module, "session_workdir", lambda _conversation_id: workdir)
    tool = RunPythonTool.__new__(RunPythonTool)
    tool._conversation_id = "conversation"

    result = tool._execute_sync(
        {"action": "read_text", "path": "outputs/packets.txt", "text_limit": 3}
    )

    assert result["text"] == "abc"
    assert result["page"]["next_offset"] == 3


def test_stdout_cap_is_disclosed_as_incomplete(workdir: Path) -> None:
    stdout = "x" * (TEXT_PAGE_CHARS + 50)
    payload = {"ok": True, "stdout": stdout, "stdout_truncated": True}

    attach_stdout_continuation(
        payload,
        workdir=workdir,
        stdout=stdout,
        tool_call_id="call-runtime-cap",
        capture_complete=False,
    )

    summary = json.loads(payload["_llm_summary"])
    assert summary["stdout_capture_complete"] is False
    assert "do not claim" in summary["stdout_note"]


def test_stdout_reference_is_scoped_to_its_conversation(workdir: Path, tmp_path: Path) -> None:
    stdout = "private\n" * 400
    payload = {"ok": True, "stdout": stdout}
    attach_stdout_continuation(
        payload,
        workdir=workdir,
        stdout=stdout,
        tool_call_id="call-scoped-output",
        capture_complete=True,
    )
    output_ref = json.loads(payload["_llm_summary"])["stdout_output_ref"]
    other_workdir = tmp_path / "other-session" / "work"
    (other_workdir / "inputs").mkdir(parents=True)
    (other_workdir / "outputs").mkdir(parents=True)

    with pytest.raises(ValueError, match="not found or has expired"):
        read_text_page(other_workdir, {"output_ref": output_ref})


@pytest.mark.parametrize(
    ("tool_input", "message"),
    [
        ({}, "exactly one"),
        ({"path": "outputs/a.txt", "output_ref": "abc"}, "exactly one"),
        ({"output_ref": "abc"}, "invalid run_python output_ref"),
        (
            {"path": "outputs/a.txt", "text_offset": -1},
            "text_offset must be at least",
        ),
        (
            {"path": "outputs/a.txt", "text_limit": MAX_TEXT_PAGE_CHARS + 1},
            "text_limit must be at least",
        ),
    ],
)
def test_read_text_rejects_ambiguous_or_invalid_pages(
    workdir: Path, tool_input: dict, message: str
) -> None:
    (workdir / "outputs" / "a.txt").write_text("abc", encoding="utf-8")

    with pytest.raises(ValueError, match=message):
        read_text_page(workdir, tool_input)
