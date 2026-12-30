"""A supervised read runs in a copy of a loaded process, and dies like before."""

from __future__ import annotations

import asyncio
import os
import sys
import textwrap
import time
from pathlib import Path

import pytest

from backend.config import settings
from backend.core.agent.supervised_reads import host_entry, process_host
from backend.core.agent.supervised_reads.process_runner import (
    ReaderProcessError,
    ReaderResponseLimitError,
)

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="copies of a process need Linux")

# The real host loop with a stand-in for the supervised reader, so nothing loads.
_PROBE = """
import os, pathlib, socket, sys, time, types
sys.path.insert(0, {root!r})
from backend.core.agent.supervised_reads import host_entry

def main(start_reader):
    data = sys.stdin.buffer.read()
    if data.startswith(b"sleep:"):
        parent = os.getpid()
        if os.fork() == 0:
            host_entry._die_with_parent(parent)
            pathlib.Path(data[6:].decode()).write_text(f"{{os.getppid()}} {{os.getpid()}}")
            time.sleep(60)
        time.sleep(60)
    elif data == b"fail":
        return 3
    elif data == b"where":
        sys.stdout.buffer.write(f"{{os.getppid()}} {{os.getpid()}}".encode())
    else:
        sys.stdout.buffer.write(data * (4096 if data == b"large" else 1))
    return 0

probe = types.ModuleType("watchdog_entry")
probe.main = main
name = "backend.core.agent.supervised_reads"
sys.modules[name + ".watchdog_entry"] = probe
sys.modules[name].watchdog_entry = probe
host_entry._load = lambda: None
host_entry.IDLE_SECONDS = {idle}
host_entry.main()
"""


@pytest.fixture
def probe_host(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, request):
    root = str(Path(__file__).resolve().parents[4])
    script = tmp_path / "host_entry.py"
    script.write_text(
        textwrap.dedent(_PROBE).format(root=root, idle=getattr(request, "param", 600))
    )
    monkeypatch.setattr(process_host, "__file__", str(tmp_path / "process_host.py"))
    monkeypatch.setattr(process_host, "_failed_at", float("-inf"))
    monkeypatch.setattr(settings, "agent_reader_host", True)
    process_host.stop()
    yield
    process_host.stop()


async def _read(payload: bytes, *, seconds: int = 10, limit: int = 100) -> bytes:
    host = await process_host.ready_host()
    assert host is not None
    return await process_host.run_in_host(
        host, payload, timeout_seconds=seconds, max_response_bytes=limit
    )


def _assert_gone(marker: Path) -> None:
    for pid in map(int, marker.read_text().split()):
        with pytest.raises(ProcessLookupError):
            os.kill(pid, 0)


async def _written(marker: Path) -> None:
    deadline = time.monotonic() + 5
    while not (marker.exists() and " " in marker.read_text()):
        assert time.monotonic() < deadline
        await asyncio.sleep(0.01)


@pytest.mark.asyncio
async def test_each_read_gets_a_process_of_its_own_from_one_loaded_host(probe_host) -> None:
    first = (await _read(b"where")).split()
    second = (await _read(b"where")).split()

    assert first[0] == second[0], "the loaded host is reused"
    assert first[1] != second[1], "a read never shares a process with another"


@pytest.mark.asyncio
async def test_a_failed_read_is_not_an_answer(probe_host) -> None:
    with pytest.raises(ReaderProcessError):
        await _read(b"fail")
    assert await _read(b"hello") == b"hello", "the next read is unaffected"


@pytest.mark.asyncio
async def test_an_oversized_response_is_refused(probe_host) -> None:
    with pytest.raises(ReaderResponseLimitError):
        await _read(b"large", limit=64)


@pytest.mark.asyncio
async def test_the_deadline_kills_the_reader_and_its_supervisor(probe_host, tmp_path) -> None:
    marker = tmp_path / "pids"
    with pytest.raises(ReaderProcessError, match="time limit"):
        await _read(f"sleep:{marker}".encode(), seconds=1)
    _assert_gone(marker)


@pytest.mark.asyncio
async def test_the_deadline_holds_while_the_event_loop_is_stalled(probe_host, tmp_path) -> None:
    marker = tmp_path / "pids"
    task = asyncio.create_task(_read(f"sleep:{marker}".encode(), seconds=1))
    await _written(marker)
    time.sleep(1.5)
    _assert_gone(marker)
    with pytest.raises(ReaderProcessError):
        await task


@pytest.mark.asyncio
async def test_cancellation_returns_only_when_the_read_is_dead(probe_host, tmp_path) -> None:
    marker = tmp_path / "pids"
    task = asyncio.create_task(_read(f"sleep:{marker}".encode()))
    await _written(marker)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    _assert_gone(marker)
    assert await _read(b"hello") == b"hello"


@pytest.mark.asyncio
async def test_a_killed_host_takes_its_reads_with_it_and_is_replaced(probe_host, tmp_path) -> None:
    marker = tmp_path / "pids"
    task = asyncio.create_task(_read(f"sleep:{marker}".encode()))
    await _written(marker)
    host = await process_host.ready_host()
    assert host is not None
    host.process.kill()
    with pytest.raises(ReaderProcessError):
        await task
    assert await _read(b"hello") == b"hello"


@pytest.mark.asyncio
@pytest.mark.parametrize("probe_host", [0.2], indirect=True)
async def test_an_idle_host_leaves_and_the_next_read_starts_another(probe_host) -> None:
    first = (await _read(b"where")).split()[0]
    host = await process_host.ready_host()
    assert host is not None
    host.process.wait(5)

    assert (await _read(b"where")).split()[0] != first


@pytest.mark.asyncio
async def test_a_host_that_cannot_load_is_not_waited_for_twice(
    probe_host, monkeypatch, tmp_path
) -> None:
    (tmp_path / "host_entry.py").write_text("raise SystemExit(1)")

    assert await process_host.ready_host() is None
    monkeypatch.setattr(process_host, "_Host", lambda: pytest.fail("tried again at once"))
    assert await process_host.ready_host() is None


def test_the_loaded_application_has_no_thread_a_copy_would_lose() -> None:
    """The real load refuses to serve when an import leaves threads behind."""
    import subprocess

    root = Path(__file__).resolve().parents[4]
    code = (
        "from backend.core.agent.supervised_reads import host_entry as h; h._load();"
        "p=h.fork_reader(); p.stdin.close(); print(p.wait(20))"
    )
    ran = subprocess.run([sys.executable, "-c", code], cwd=root, capture_output=True, timeout=120)
    assert ran.returncode == 0, ran.stderr[-2_000:].decode()


def test_a_thread_that_is_ending_does_not_stop_the_host(monkeypatch) -> None:
    listings = iter([["python", "python"], ["python", "jemalloc_bg_thd"]])
    monkeypatch.setattr(host_entry, "_thread_names", lambda: next(listings))
    assert host_entry._threads_a_fork_would_lose() == ["python"]


def test_a_thread_that_stays_is_reported(monkeypatch) -> None:
    monkeypatch.setattr(host_entry, "THREAD_EXIT_SECONDS", 0.05)
    monkeypatch.setattr(host_entry, "_thread_names", lambda: ["python", "worker"])
    assert host_entry._threads_a_fork_would_lose() == ["python", "worker"]


def test_a_forked_reader_reports_its_exit() -> None:
    exited, held = os.pipe()
    pid = os.fork()
    if pid == 0:
        os._exit(4)
    os.close(held)
    source, sink = os.pipe()
    os.close(source)
    reader = host_entry.ForkedReader(pid, sink, exited)
    assert reader.wait(5) == 4
    reader.kill()
    reader.stdin.close()
