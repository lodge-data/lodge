"""Hold the application loaded and copy it for each supervised read.

Loading the application takes a reader about twelve seconds on a four-CPU
replica, and a read itself a fraction of one. This process loads it once and
forks for every request, so each read still runs in a process of its own, with
its own deadline, memory ceiling and database session, and nothing it does can
reach the next one.

It serves the process that started it over an inherited socket and nobody else.
"""

from __future__ import annotations

import ctypes
import gc
import json
import os
import select
import signal
import socket
import subprocess
import sys
import time
import traceback
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import NoReturn

IDLE_SECONDS = 600.0
READY = b"ready"
STARTED = b"started\n"
# What opening a table and reading it reserves beyond the loaded application.
READ_ADDRESS_SPACE_BYTES = 768 * 1024 * 1024
_PR_SET_PDEATHSIG = 1
_PR_SET_CHILD_SUBREAPER = 36
# jemalloc restarts its own background thread in a forked child.
_FORK_SAFE_THREADS = frozenset({"jemalloc_bg_thd"})
THREAD_EXIT_SECONDS = 5.0


@dataclass
class _Read:
    pid: int
    #: Reads as ended once the process and everything it forked are gone: they
    #: hold the other end, and nothing is ever written to it.
    exited: int
    lifeline: socket.socket
    deadline: float


class ForkedReader:
    """The part of ``subprocess.Popen`` the watchdog uses, for a forked child."""

    def __init__(self, pid: int, stdin: int, exited: int) -> None:
        self.pid = pid
        self.stdin = os.fdopen(stdin, "wb")
        self._exited = exited
        self._returncode: int | None = None

    def wait(self, timeout: float | None = None) -> int:
        if self._returncode is None:
            poller = select.poll()
            poller.register(self._exited, select.POLLIN)
            if not poller.poll(None if timeout is None else max(0, int(timeout * 1000))):
                raise subprocess.TimeoutExpired("reader", timeout or 0)
            self._returncode = os.waitstatus_to_exitcode(os.waitpid(self.pid, 0)[1])
            os.close(self._exited)
        return self._returncode

    def kill(self) -> None:
        if self._returncode is None:
            os.kill(self.pid, signal.SIGKILL)


def _die_with_parent(parent: int) -> None:
    ctypes.CDLL(None, use_errno=True).prctl(_PR_SET_PDEATHSIG, signal.SIGKILL)
    if os.getppid() != parent:
        os._exit(1)


def _leave(main: Callable[[], int | None]) -> NoReturn:
    """Run one forked child to its end without returning to its parent's stack."""
    code = 1
    try:
        code = main() or 0
        sys.stdout.flush()
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else 1
    except BaseException:
        traceback.print_exc()
    finally:
        os._exit(code)


def _use_as_stdin(descriptor: int) -> None:
    os.dup2(descriptor, 0)
    os.close(descriptor)
    sys.stdin = open(0, encoding="utf-8", closefd=False)  # noqa: SIM115


def fork_reader() -> ForkedReader:
    """Start the reader as a copy of this loaded process."""
    from backend.core.agent.supervised_reads import reader_entry

    source, sink = os.pipe()
    exited, _held_until_exit = os.pipe()
    parent = os.getpid()
    pid = os.fork()
    if pid:
        os.close(source)
        os.close(_held_until_exit)
        return ForkedReader(pid, sink, exited)

    def read() -> None:
        _die_with_parent(parent)
        os.close(sink)
        os.close(exited)
        _use_as_stdin(source)
        reader_entry.main()

    _leave(read)


def _load() -> None:
    """Import what a reader imports, before any request exists."""
    from backend.core.agent.supervised_reads import reader_entry

    # Every reader inherits the address space reserved here, and its ceiling
    # counts it, so this process takes a reader's allocator limits first.
    reader_entry.limit_library_threads()
    reader_entry.limit_malloc_arenas()

    import duckdb
    import redis  # noqa: F401
    from sqlalchemy.orm import configure_mappers

    import backend.core.agent.project_sql_query_tool
    import backend.core.agent.spreadsheet.query_tools
    import backend.core.agent.supervised_reads.process_context
    import backend.core.agent.supervised_reads.watchdog_entry
    import backend.core.db.role_validation
    import backend.core.db.session
    import backend.core.db.statement_budget  # noqa: F401
    from backend.models.registry import register_models

    register_models()
    configure_mappers()
    # Importing DuckDB opens a default database with a thread per core, and a
    # forked child would inherit its locks without the threads that hold them.
    duckdb.execute("SET threads=1")
    duckdb.default_connection().close()
    unsafe = _threads_a_fork_would_lose()
    if len(unsafe) > 1:
        raise RuntimeError(f"Reader host has threads a fork would lose: {sorted(unsafe)}")
    gc.collect()
    gc.freeze()
    room = reader_entry.MAX_ADDRESS_SPACE_BYTES - _address_space_bytes()
    if room < READ_ADDRESS_SPACE_BYTES:
        raise RuntimeError(f"Reader host leaves a read {room >> 20} MiB of address space")


def _address_space_bytes() -> int:
    pages = int(Path("/proc/self/statm").read_text().split()[0])
    return pages * os.sysconf("SC_PAGE_SIZE")


def _thread_names() -> list[str]:
    names = []
    for task in Path("/proc/self/task").iterdir():
        try:
            names.append((task / "comm").read_text().strip())
        except (FileNotFoundError, ProcessLookupError):
            # It ended between being listed and being read.
            continue
    return names


def _threads_a_fork_would_lose() -> list[str]:
    """The threads left, this one included, once finished ones have gone.

    A thread that has been joined stays listed until the kernel reaps it, which
    takes a moment on a busy machine.
    """
    deadline = time.monotonic() + THREAD_EXIT_SECONDS
    while True:
        unsafe = [name for name in _thread_names() if name not in _FORK_SAFE_THREADS]
        if len(unsafe) <= 1 or time.monotonic() >= deadline:
            return unsafe
        time.sleep(0.01)


def _kill(pid: int) -> None:
    try:
        os.killpg(pid, signal.SIGKILL)
    except ProcessLookupError:
        # The child has not started its own group yet.
        os.kill(pid, signal.SIGKILL)


def _start(control: socket.socket, reads: list[_Read]) -> _Read | None:
    message, descriptors, _, _ = socket.recv_fds(control, 1024, 3)
    if not message:
        return None
    source, sink, lifeline = descriptors
    exited, _held_until_exit = os.pipe()
    parent = os.getpid()
    pid = os.fork()
    if pid == 0:

        def supervise() -> int:
            from backend.core.agent.supervised_reads import watchdog_entry

            os.setsid()
            _die_with_parent(parent)
            os.close(lifeline)
            os.close(exited)
            control.close()
            for other in reads:
                other.lifeline.close()
                os.close(other.exited)
            _use_as_stdin(source)
            os.dup2(sink, 1)
            os.close(sink)
            return watchdog_entry.main(fork_reader)

        _leave(supervise)
    os.close(source)
    os.close(sink)
    os.close(_held_until_exit)
    caller = socket.socket(fileno=lifeline)
    _tell(caller, STARTED)
    seconds = float(json.loads(message)["timeout_seconds"])
    return _Read(pid, exited, caller, time.monotonic() + seconds)


def _tell(caller: socket.socket, message: bytes) -> None:
    try:
        caller.sendall(message)
    except OSError:
        pass  # The caller is gone; its closed lifeline ends the read.


def _finish(read: _Read) -> None:
    # Kill the group before reaping its leader, while the id still belongs to it.
    try:
        os.killpg(read.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    code = os.waitstatus_to_exitcode(os.waitpid(read.pid, 0)[1])
    # Its reader comes to this process when it dies first; wait until it is gone too.
    while True:
        try:
            os.waitpid(-read.pid, 0)
        except ChildProcessError:
            break
    os.close(read.exited)
    _tell(read.lifeline, f"{code}\n".encode())
    read.lifeline.close()


def serve(control: socket.socket) -> None:
    reads: list[_Read] = []
    abandoned: set[int] = set()
    idle_since = time.monotonic()
    while True:
        now = time.monotonic()
        if not reads and now - idle_since >= IDLE_SECONDS:
            return
        wake_at = min((read.deadline for read in reads), default=idle_since + IDLE_SECONDS)
        poller = select.poll()
        poller.register(control, select.POLLIN)
        for read in reads:
            poller.register(read.exited, select.POLLIN)
            if read.pid not in abandoned:
                poller.register(read.lifeline, select.POLLIN)
        # A killed read has no deadline left, and poll takes no infinite wait.
        pause = min(max(0.0, wake_at - now), 60.0)
        ready = {descriptor for descriptor, _ in poller.poll(pause * 1000 + 1)}
        for read in list(reads):
            if read.exited in ready:
                reads.remove(read)
                abandoned.discard(read.pid)
                _finish(read)
                idle_since = time.monotonic()
            elif read.lifeline.fileno() in ready or time.monotonic() >= read.deadline:
                # The caller only ever closes its end, to say it no longer waits.
                abandoned.add(read.pid)
                read.deadline = float("inf")
                _kill(read.pid)
        if control.fileno() in ready:
            started = _start(control, reads)
            if started is None:
                for read in reads:
                    _kill(read.pid)
                    _finish(read)
                return
            reads.append(started)


def main() -> None:
    control = socket.socket(fileno=int(sys.argv[1]))
    ctypes.CDLL(None).prctl(_PR_SET_CHILD_SUBREAPER, 1)
    sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
    _load()
    control.sendall(READY)
    serve(control)


if __name__ == "__main__":
    main()
