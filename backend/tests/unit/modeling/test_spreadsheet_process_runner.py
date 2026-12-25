import asyncio
import os
import time
from pathlib import Path

import pytest

from backend.core.agent.supervised_reads import reader_entry
from backend.core.agent.supervised_reads.process_runner import (
    ReaderProcessError,
    run_reader_process,
)


@pytest.fixture
def child(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    (tmp_path / "reader_probe.py").write_text(
        """import os, pathlib, sys, time
data = sys.stdin.buffer.read()
if data.startswith(b'sleep:'):
    pathlib.Path(data[6:].decode()).write_text(str(os.getpid()))
    time.sleep(60)
elif data == b'large':
    sys.stdout.buffer.write(b'x' * 2048)
else:
    sys.stdout.buffer.write(data)
"""
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.setenv("PYTHONPATH", str(tmp_path))
    return tmp_path


def _wait_until_gone(pid: int) -> None:
    # The reader is the watchdog's child, so init reaps the killed process a
    # moment later; until then its pid still answers.
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return
        time.sleep(0.01)
    pytest.fail("the reader outlived its cancellation")


def test_result_budget_counts_encoded_bytes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(reader_entry, "_MAX_RESULT_BYTES", 10)
    reader_entry._check_result_bytes({"x": "a"})
    with pytest.raises(ValueError, match="byte budget"):
        reader_entry._check_result_bytes({"x": "\x00\x00"})


@pytest.mark.asyncio
async def test_reader_returns_complete_response(child: Path) -> None:
    assert (
        await run_reader_process(
            "reader_probe", b"hello", timeout_seconds=2, max_response_bytes=100
        )
        == b"hello"
    )


@pytest.mark.asyncio
async def test_reader_rejects_oversized_response(child: Path) -> None:
    with pytest.raises(ReaderProcessError, match="byte budget"):
        await run_reader_process("reader_probe", b"large", timeout_seconds=2, max_response_bytes=10)


@pytest.mark.asyncio
async def test_timeout_kills_the_child(child: Path) -> None:
    marker = child / "pid"
    with pytest.raises(ReaderProcessError, match="time limit"):
        await run_reader_process(
            "reader_probe", f"sleep:{marker}".encode(), timeout_seconds=1, max_response_bytes=100
        )
    _wait_until_gone(int(marker.read_text()))


@pytest.mark.asyncio
async def test_cancellation_kills_the_child(child: Path) -> None:
    marker = child / "pid"
    task = asyncio.create_task(
        run_reader_process(
            "reader_probe", f"sleep:{marker}".encode(), timeout_seconds=10, max_response_bytes=100
        )
    )
    for _ in range(100):
        if marker.exists():
            break
        await asyncio.sleep(0.01)
    assert marker.exists()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    _wait_until_gone(int(marker.read_text()))


@pytest.mark.asyncio
async def test_cancellation_during_spawn_reaps_the_child(
    child: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    launch = asyncio.create_subprocess_exec
    started, release = asyncio.Event(), asyncio.Event()
    spawned = []

    async def paused_launch(*args, **kwargs):
        process = await launch(*args, **kwargs)
        spawned.append(process)
        started.set()
        await release.wait()
        return process

    monkeypatch.setattr(asyncio, "create_subprocess_exec", paused_launch)
    task = asyncio.create_task(
        run_reader_process("reader_probe", b"hello", timeout_seconds=10, max_response_bytes=100)
    )
    await asyncio.wait_for(started.wait(), 5)
    task.cancel()
    await asyncio.sleep(0)
    task.cancel()
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    try:
        assert spawned[0].returncode is not None
        with pytest.raises(ProcessLookupError):
            os.kill(spawned[0].pid, 0)
    finally:
        if spawned[0].returncode is None:
            os.killpg(spawned[0].pid, 9)
            await spawned[0].wait()


@pytest.mark.asyncio
async def test_watchdog_stops_the_child_even_if_the_event_loop_stalls(child: Path) -> None:
    marker = child / "pid"
    task = asyncio.create_task(
        run_reader_process(
            "reader_probe", f"sleep:{marker}".encode(), timeout_seconds=1, max_response_bytes=100
        )
    )
    for _ in range(100):
        if marker.exists():
            break
        await asyncio.sleep(0.01)
    assert marker.exists()
    time.sleep(2)
    _wait_until_gone(int(marker.read_text()))
    with pytest.raises(ReaderProcessError):
        await task
