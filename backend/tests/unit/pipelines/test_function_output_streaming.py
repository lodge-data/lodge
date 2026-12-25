"""Unit tests for streamed function outputs (emit_output + merge)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

import backend.modules.managed_pipelines.function_runtime as op_runtime
import backend.modules.managed_pipelines.function_subprocess as op_subprocess
from backend.core.functions._function_runner import _make_emit_output
from backend.modules.managed_pipelines.service import ManagedPipelineValidationError

pytestmark = pytest.mark.unit


def test_emit_output_appends_ndjson_lines(tmp_path: Path) -> None:
    path = tmp_path / "outputs.ndjson"
    emit, close = _make_emit_output(str(path))
    emit({"asset_kind": "file", "filename": "a.html"})
    emit({"asset_kind": "file", "filename": "b.html"})
    close()

    lines = [json.loads(line) for line in path.read_text().splitlines() if line]
    assert lines == [
        {"asset_kind": "file", "filename": "a.html"},
        {"asset_kind": "file", "filename": "b.html"},
    ]


def test_emit_output_rejects_non_dict(tmp_path: Path) -> None:
    emit, close = _make_emit_output(str(tmp_path / "o.ndjson"))
    with pytest.raises(TypeError):
        emit(["not", "a", "dict"])
    close()


def test_emit_output_without_path_is_unavailable() -> None:
    emit, close = _make_emit_output(None)
    with pytest.raises(RuntimeError, match="emit_output is unavailable"):
        emit({"asset_kind": "file"})
    close()  # no-op


def test_merge_streamed_outputs_appends_past_manifest_cap(tmp_path: Path) -> None:
    """A large fan-out emitted to NDJSON is merged into the manifest outputs,
    bypassing the single-manifest cap that fails one giant returned list."""
    path = tmp_path / "outputs.ndjson"
    with path.open("w", encoding="utf-8") as handle:
        for i in range(2000):
            handle.write(json.dumps({"asset_kind": "file", "filename": f"p{i}.html"}))
            handle.write("\n")
    manifest: dict = {"outputs": []}

    op_runtime._merge_streamed_outputs(manifest, path)

    assert len(manifest["outputs"]) == 2000
    assert manifest["outputs"][0]["filename"] == "p0.html"
    assert manifest["outputs"][-1]["filename"] == "p1999.html"


def test_merge_streamed_outputs_combines_with_returned_outputs(tmp_path: Path) -> None:
    path = tmp_path / "outputs.ndjson"
    path.write_text(json.dumps({"asset_kind": "file", "filename": "streamed.html"}) + "\n")
    manifest: dict = {"outputs": [{"asset_kind": "file", "filename": "returned.html"}]}

    op_runtime._merge_streamed_outputs(manifest, path)

    filenames = [o["filename"] for o in manifest["outputs"]]
    assert filenames == ["returned.html", "streamed.html"]


def test_merge_streamed_outputs_no_file_is_noop(tmp_path: Path) -> None:
    manifest: dict = {"outputs": [{"asset_kind": "file"}]}
    op_runtime._merge_streamed_outputs(manifest, tmp_path / "missing.ndjson")
    assert len(manifest["outputs"]) == 1


def test_merge_streamed_outputs_rejects_oversized_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "outputs.ndjson"
    path.write_text(json.dumps({"asset_kind": "file"}) + "\n")
    monkeypatch.setattr(op_subprocess, "_MAX_STREAMED_OUTPUTS_BYTES", 1)
    with pytest.raises(ManagedPipelineValidationError, match="streamed outputs are too large"):
        op_runtime._merge_streamed_outputs({"outputs": []}, path)


def test_merge_streamed_outputs_rejects_invalid_json(tmp_path: Path) -> None:
    path = tmp_path / "outputs.ndjson"
    path.write_text("{not json}\n")
    with pytest.raises(ManagedPipelineValidationError, match="invalid JSON"):
        op_runtime._merge_streamed_outputs({"outputs": []}, path)
