"""A Python runner that runs out of memory is run again at the host ceiling,
and the runner writes its output without a second full copy of the frame."""

from __future__ import annotations

import importlib.util
import json
import subprocess
from pathlib import Path

import pandas as pd
import pyarrow.parquet as pq
import pytest

import backend.core.transforms.runners.python_subprocess as python_subprocess
from backend.config import settings

_RUNNER = Path(python_subprocess.__file__).with_name("python.py")


def _runner_module():
    spec = importlib.util.spec_from_file_location("lodge_python_runner", _RUNNER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _launcher(limits_seen: list[int], *, fits_at_mb: int, exception_type="ArrowMemoryError"):
    """Fails like the real runner below ``fits_at_mb``; succeeds at or above it."""

    def launch(**kwargs):
        limits_seen.append(kwargs["memory_mb"])
        if kwargs["memory_mb"] < fits_at_mb:
            kwargs["error_path"].write_text(
                json.dumps(
                    {
                        "exception_type": exception_type,
                        "failure_stage": "output_write",
                        "frames": [],
                    }
                )
            )
            kwargs["output_path"].write_bytes(b"partial")
            return subprocess.CompletedProcess([], 5, "", "")
        assert not kwargs["error_path"].exists(), "a retry must not see the last error file"
        pd.DataFrame({"n": [1]}).to_parquet(kwargs["output_path"], index=False)
        return subprocess.CompletedProcess([], 0, "", "")

    return launch


def _run(tmp_path: Path, memory_mb: int) -> subprocess.CompletedProcess:
    return python_subprocess.run_python_subprocess(
        runner_path=tmp_path / "runner.py",
        output_path=tmp_path / "output.parquet",
        source_path=tmp_path / "source.py",
        inputs_path=tmp_path / "inputs.json",
        error_path=tmp_path / "error.json",
        timeout_seconds=10,
        memory_mb=memory_mb,
        cpu_seconds=5,
        file_mb=8,
        proc_cap=4,
    )


@pytest.fixture
def ceiling(monkeypatch):
    monkeypatch.setattr(settings, "transform_runner_max_memory_mb", 4096)
    return 4096


@pytest.mark.parametrize("exception_type", ["ArrowMemoryError", "MemoryError"])
def test_out_of_memory_is_retried_at_the_ceiling(tmp_path, monkeypatch, ceiling, exception_type):
    seen: list[int] = []
    monkeypatch.setattr(
        python_subprocess,
        "_launch",
        _launcher(seen, fits_at_mb=ceiling, exception_type=exception_type),
    )

    completed = _run(tmp_path, memory_mb=2048)

    assert seen == [2048, ceiling]
    assert completed.returncode == 0
    assert pd.read_parquet(tmp_path / "output.parquet")["n"].tolist() == [1]


@pytest.mark.parametrize("memory_mb, expected", [(2048, [2048, 4096]), (4096, [4096])])
def test_out_of_memory_is_retried_at_most_once(tmp_path, monkeypatch, ceiling, memory_mb, expected):
    seen: list[int] = []
    monkeypatch.setattr(python_subprocess, "_launch", _launcher(seen, fits_at_mb=10**9))

    completed = _run(tmp_path, memory_mb=memory_mb)

    assert seen == expected
    assert completed.returncode == 5
    assert json.loads((tmp_path / "error.json").read_text())["exception_type"] == "ArrowMemoryError"


def test_other_failures_are_not_retried(tmp_path, monkeypatch, ceiling):
    seen: list[int] = []
    monkeypatch.setattr(
        python_subprocess,
        "_launch",
        _launcher(seen, fits_at_mb=10**9, exception_type="OSError"),
    )

    assert _run(tmp_path, memory_mb=2048).returncode == 5
    assert seen == [2048]


def test_chunked_write_round_trips_every_row_and_type(tmp_path, monkeypatch):
    """Slices whose object column is all null keep the column's real type, and
    nothing is dropped across slice boundaries."""
    runner = _runner_module()
    monkeypatch.setattr(runner, "_OUTPUT_WRITE_SLICE_BYTES", 4096)
    rows = 5000
    sources = [None] * rows
    sources[-1] = json.dumps([{"input": "bts_legs", "row_id": "r"}] * 3000)
    frame = pd.DataFrame(
        {
            "n": range(rows),
            "label": [f"row {i}" for i in range(rows)],
            "__lodge_row_sources": sources,
        }
    )
    out = tmp_path / "out.parquet"

    runner._write_output(frame, out)

    assert pq.ParquetFile(out).num_row_groups > 1
    pd.testing.assert_frame_equal(pd.read_parquet(out), frame)


def test_mixed_object_column_is_widened_as_before(tmp_path, monkeypatch):
    runner = _runner_module()
    monkeypatch.setattr(runner, "_OUTPUT_WRITE_SLICE_BYTES", 64)
    frame = pd.DataFrame({"v": pd.Series([1, 2, 2.5] * 50, dtype=object)})
    out = tmp_path / "out.parquet"

    runner._write_output(frame, out)

    expected = tmp_path / "expected.parquet"
    frame.to_parquet(expected, engine="pyarrow", index=False)
    pd.testing.assert_frame_equal(pd.read_parquet(out), pd.read_parquet(expected))


def test_chunked_write_of_an_empty_frame_keeps_its_columns(tmp_path):
    runner = _runner_module()
    frame = pd.DataFrame({"n": pd.Series([], dtype="int64")})
    out = tmp_path / "out.parquet"

    runner._write_output(frame, out)

    pd.testing.assert_frame_equal(pd.read_parquet(out), frame)
