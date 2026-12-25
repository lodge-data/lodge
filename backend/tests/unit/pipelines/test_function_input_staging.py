"""Unit tests for large-input disk staging + the constrained staged reader."""

from __future__ import annotations

import gzip
import io
import json
import os
from base64 import b64decode
from pathlib import Path
from typing import Any

import pytest

import backend.modules.managed_pipelines.function_inputs as op_inputs
import backend.modules.managed_pipelines.function_runtime as op_runtime
import backend.modules.managed_pipelines.function_subprocess as op_subprocess
from backend.core.functions._function_runner import _make_open_input

pytestmark = pytest.mark.unit


class _FakeStorage:
    def __init__(self, blobs: dict[str, bytes]) -> None:
        self.blobs = blobs
        self.gets: list[str] = []

    def get(self, key: str) -> bytes:
        self.gets.append(key)
        return self.blobs[key]


def test_blob_input_fields_inlines_small_blob(monkeypatch: pytest.MonkeyPatch) -> None:
    storage = _FakeStorage({"k": b"hello"})
    monkeypatch.setattr(op_inputs, "get_object_storage", lambda: storage)

    fields = op_inputs._blob_input_fields(blob_key="k", filename="x.txt", size_hint=5, kind="file")

    assert b64decode(fields["content_base64"]) == b"hello"
    assert fields["size_bytes"] == 5
    assert op_inputs.STAGE_BLOB_KEY not in fields


def test_blob_input_fields_stages_large_blob(monkeypatch: pytest.MonkeyPatch) -> None:
    big = b"x" * (op_inputs._MAX_INLINE_BLOB_BYTES + 1)
    storage = _FakeStorage({"k": big})
    monkeypatch.setattr(op_inputs, "get_object_storage", lambda: storage)

    fields = op_inputs._blob_input_fields(
        blob_key="k",
        filename="big.gz",
        size_hint=len(big),
        kind="file",
    )

    # No inline bytes; a staging marker the runtime resolves instead.
    assert "content_base64" not in fields
    assert fields["staged_input"] is True
    assert fields[op_inputs.STAGE_BLOB_KEY] == {"blob_key": "k", "filename": "big.gz"}
    assert fields["size_bytes"] == len(big)


def test_blob_input_fields_rejects_above_staged_ceiling(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(op_inputs, "get_object_storage", lambda: _FakeStorage({}))
    with pytest.raises(op_inputs.ManagedPipelineValidationError, match="exceeds"):
        op_inputs._blob_input_fields(
            blob_key="k",
            filename="huge.bin",
            size_hint=op_inputs._MAX_STAGED_BLOB_BYTES + 1,
            kind="file",
        )


def test_stage_input_blobs_writes_file_and_sets_path(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    payload = gzip.compress(b'{"a":1}\n')
    storage = _FakeStorage({"k": payload})
    monkeypatch.setattr(op_subprocess, "get_object_storage", lambda: storage)
    context: dict[str, Any] = {
        "inputs": [
            {
                "asset_kind": "file",
                "staged_input": True,
                op_inputs.STAGE_BLOB_KEY: {"blob_key": "k", "filename": "data.jsonl.gz"},
            }
        ]
    }

    staged_bytes = op_runtime._stage_input_blobs(context, tmp_path)

    entry = context["inputs"][0]
    assert staged_bytes == len(payload)
    assert entry["staged_path"] == "inputs/data.jsonl.gz"
    # Marker removed; bytes are on disk, not in the context.
    assert op_inputs.STAGE_BLOB_KEY not in entry
    assert (tmp_path / "inputs" / "data.jsonl.gz").read_bytes() == payload


def test_runner_limits_always_cover_output_write_ceiling() -> None:
    # Even with no input, file_mb must cover the streamed-output ceiling: the
    # runner's default 32MB RLIMIT_FSIZE otherwise kills a legitimate large
    # output write with EFBIG before the runtime's own cap is reached.
    ceiling_mb = op_runtime._MAX_STREAMED_OUTPUTS_BYTES // (1024 * 1024)
    assert op_runtime._runner_limits(0).file_mb >= ceiling_mb

    large = op_runtime._runner_limits(40 * 1024 * 1024)
    assert large.memory_mb > 512
    assert large.file_mb >= ceiling_mb
    assert large.cpu_seconds > 30


def test_inline_table_rows_size_the_processing_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import uuid

    from backend.models.automation import Function

    # A DataTable input arrives as rows inside the context, not as a staged
    # file. Those rows are parsed and processed like any other input, so a
    # function fed a 2.5MB table gets more CPU and wall time than one fed none.
    rows = [{"value": "x" * 1000} for _ in range(2560)]
    function = Function(
        id=uuid.uuid4(), project_id=uuid.uuid4(), name="plant", source_code="def run(c): pass"
    )
    seen: list[tuple[list[str], int]] = []

    class _Stop(Exception):
        pass

    def capture(args, env, **kwargs):
        seen.append((args, kwargs["timeout"]))
        raise _Stop

    monkeypatch.setattr(op_subprocess, "_run_function_subprocess", capture)
    for inputs in ([], [{"upstream_node_key": "table", "rows": rows}]):
        with pytest.raises(_Stop):
            op_subprocess._execute_function_subprocess(function, {"inputs": inputs}, set())

    (empty_args, empty_timeout), (table_args, table_timeout) = seen
    assert _cpu_seconds(empty_args) == 30
    assert empty_timeout == 45
    # About 2.5MB of rows counts as 2 whole megabytes at 16s each.
    assert _cpu_seconds(table_args) == 30 + 2 * 16
    assert table_timeout == 45 + 2 * 16


def _cpu_seconds(args: list[str]) -> int:
    return int(args[args.index("--cpu-seconds") + 1])


def test_package_backed_function_uses_scientific_library_memory_budget(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import uuid

    from backend.models.automation import Function

    package_path = tmp_path / "packages"
    package_path.mkdir()
    function = Function(
        id=uuid.uuid4(), project_id=uuid.uuid4(), name="solver", source_code="def run(c): pass"
    )
    seen: list[list[str]] = []

    class _Stop(Exception):
        pass

    def capture(args, env, **kwargs):
        seen.append(args)
        raise _Stop

    monkeypatch.setattr(op_subprocess, "_run_function_subprocess", capture)
    with pytest.raises(_Stop):
        op_subprocess._execute_function_subprocess(
            function, {"inputs": []}, set(), package_path=package_path
        )
    assert seen[0][seen[0].index("--memory-mb") + 1] == "2048"
    assert op_subprocess._runner_limits(0).memory_mb == 512


def test_open_input_reads_staged_file_and_streams_gzip(tmp_path: Path) -> None:
    inputs_dir = tmp_path / "inputs"
    inputs_dir.mkdir()
    rows = [{"i": i} for i in range(3)]
    (inputs_dir / "d.jsonl.gz").write_bytes(
        gzip.compress(b"".join(json.dumps(r).encode() + b"\n" for r in rows))
    )
    cwd = os.getcwd()
    os.chdir(tmp_path)
    try:
        open_input = _make_open_input()
        out = []
        with gzip.GzipFile(fileobj=open_input("inputs/d.jsonl.gz")) as gz:
            for raw in io.TextIOWrapper(gz, "utf-8"):
                out.append(json.loads(raw))
        assert out == rows
    finally:
        os.chdir(cwd)


def test_open_input_rejects_path_traversal(tmp_path: Path) -> None:
    (tmp_path / "inputs").mkdir()
    secret = tmp_path / "secret.txt"
    secret.write_text("nope")
    cwd = os.getcwd()
    os.chdir(tmp_path)
    try:
        open_input = _make_open_input()
        with pytest.raises(ValueError, match="outside the staged inputs"):
            open_input("inputs/../secret.txt")
        with pytest.raises(ValueError, match="outside the staged inputs"):
            open_input("../secret.txt")
    finally:
        os.chdir(cwd)


def test_open_input_rejects_write_mode(tmp_path: Path) -> None:
    (tmp_path / "inputs").mkdir()
    cwd = os.getcwd()
    os.chdir(tmp_path)
    try:
        with pytest.raises(ValueError, match="read modes"):
            _make_open_input()("inputs/x", mode="wb")
    finally:
        os.chdir(cwd)


def test_staging_reads_in_the_function_project_scope(monkeypatch: pytest.MonkeyPatch) -> None:
    import uuid

    from backend.core.middleware.tenant_context import get_tenant_id
    from backend.models.automation import Function

    function = Function(
        id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        name="parse",
        source_code="def run(context):\n    return {}\n",
    )
    seen: list[object] = []

    class _Stop(Exception):
        pass

    def fake_stage(context: dict[str, Any], tmpdir: Path) -> int:
        seen.append(get_tenant_id())
        raise _Stop

    monkeypatch.setattr(op_subprocess, "_stage_input_blobs", fake_stage)
    with pytest.raises(_Stop):
        op_subprocess._execute_function_subprocess(function, {"inputs": []}, set())

    assert seen == [function.tenant_id]
