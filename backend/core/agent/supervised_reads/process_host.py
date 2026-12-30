"""Run supervised reads in copies of a process that already loaded the application.

``host_entry`` explains why. This side starts that process, hands it each read,
and waits. Where it cannot run (another operating system, a failed start), the
caller launches a reader from nothing as before, only slower.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import select
import socket
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from backend.config import settings
from backend.core.agent.supervised_reads.host_entry import READY, STARTED
from backend.core.agent.supervised_reads.process_runner import (
    ReaderProcessError,
    ReaderResponseLimitError,
    settle,
)

logger = logging.getLogger(__name__)
_START_SECONDS = 45.0
_RETRY_SECONDS = 60.0


class ReaderHostUnavailable(RuntimeError):
    """No loaded process took the read, so nothing of it has run."""


class _Host:
    def __init__(self) -> None:
        self.owner = os.getpid()
        self.control, theirs = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        with theirs:
            self.process = subprocess.Popen(
                [
                    sys.executable,
                    str(Path(__file__).with_name("host_entry.py")),
                    str(theirs.fileno()),
                ],
                stdin=subprocess.DEVNULL,
                stdout=sys.stderr.fileno() if _has_fileno(sys.stderr) else subprocess.DEVNULL,
                pass_fds=(theirs.fileno(),),
                start_new_session=True,
            )
        self._ready = False
        self._waiting = threading.Lock()

    def alive(self) -> bool:
        return self.owner == os.getpid() and self.process.poll() is None

    def wait_until_ready(self, seconds: float) -> bool:
        with self._waiting:
            if not self._ready and select.select([self.control], [], [], seconds)[0]:
                try:
                    self._ready = self.control.recv(len(READY)) == READY
                except OSError:
                    self._ready = False
            return self._ready

    def close(self) -> None:
        """The host stops its reads and leaves when its socket closes."""
        self.control.close()


def _has_fileno(stream: object) -> bool:
    try:
        stream.fileno()  # type: ignore[attr-defined]
    except (AttributeError, OSError, ValueError):
        return False
    return True


_lock = threading.Lock()
_host: _Host | None = None
_failed_at = float("-inf")
_threads = ThreadPoolExecutor(max_workers=4, thread_name_prefix="lodge-reader-host")


def _current_host() -> _Host | None:
    global _host
    if sys.platform != "linux" or not settings.agent_reader_host:
        return None
    with _lock:
        if _host is not None and _host.alive():
            return _host
        if _host is not None and _host.owner == os.getpid():
            _host.close()
        _host = None
        if time.monotonic() - _failed_at < _RETRY_SECONDS:
            return None
        try:
            _host = _Host()
        except OSError:
            logger.exception("Reader host could not start")
            _note_failure()
        return _host


def _note_failure() -> None:
    global _failed_at
    _failed_at = time.monotonic()


def warm_up() -> None:
    """Start loading now, so the first read of a turn does not wait for it."""
    _current_host()


def stop() -> None:
    global _host
    with _lock:
        if _host is not None and _host.owner == os.getpid():
            _host.close()
            _host.process.wait()
        _host = None


class _HostedRead:
    def __init__(self, payload: bytes, timeout_seconds: int, max_response_bytes: int) -> None:
        self._payload = payload
        self._timeout = timeout_seconds
        self._limit = max_response_bytes
        self._lifeline, self._host_end = socket.socketpair()
        self._abandoned = False

    def abandon(self) -> None:
        """Have the host kill the read; ``run`` returns once it is gone."""
        self._abandoned = True
        try:
            self._lifeline.shutdown(socket.SHUT_WR)
        except OSError:
            pass

    def run(self, host: _Host) -> bytes:
        source, to_reader = os.pipe()
        from_reader, sink = os.pipe()
        with (
            self._lifeline,
            os.fdopen(to_reader, "wb", buffering=0) as request,
            os.fdopen(from_reader, "rb", buffering=0) as response,
        ):
            try:
                with self._host_end:
                    socket.send_fds(
                        host.control,
                        [json.dumps({"timeout_seconds": self._timeout}).encode()],
                        [source, sink, self._host_end.fileno()],
                    )
            except OSError as exc:
                raise ReaderHostUnavailable from exc
            finally:
                os.close(source)
                os.close(sink)
            status = self._lifeline.makefile("rb")
            if status.readline() != STARTED:
                raise ReaderHostUnavailable
            try:
                remaining = memoryview(self._payload)
                while remaining:
                    remaining = remaining[request.write(remaining) :]
            except BrokenPipeError:
                pass  # It was stopped; its exit status says so.
            request.close()
            result = bytearray()
            while block := response.read(65536):
                result.extend(block)
                if len(result) > self._limit:
                    self.abandon()
                    status.read()
                    raise ReaderResponseLimitError("Reader response exceeds its byte budget.")
            if status.readline() != b"0\n" or self._abandoned:
                raise ReaderProcessError("Reader stopped or exceeded its time limit.")
            return bytes(result)


async def _in_thread(function, *args):
    return await asyncio.get_running_loop().run_in_executor(_threads, function, *args)


async def ready_host() -> _Host | None:
    """The loaded process, once it can take a read; None when there is none."""
    host = _current_host()
    if host is None:
        return None
    if await _in_thread(host.wait_until_ready, _START_SECONDS):
        return host
    if host.alive():
        host.process.kill()
    logger.warning("Reader host did not load; readers start from nothing for now")
    _note_failure()
    return None


async def run_in_host(
    host: _Host, payload: bytes, *, timeout_seconds: int, max_response_bytes: int
) -> bytes:
    """Run one read, and on cancellation return only after it is dead."""
    read = _HostedRead(payload, timeout_seconds, max_response_bytes)
    work = asyncio.ensure_future(_in_thread(read.run, host))
    try:
        return await asyncio.shield(work)
    except asyncio.CancelledError:
        read.abandon()
        try:
            await settle(work)
        except Exception:
            logger.debug("Cancelled read ended", exc_info=True)
        raise
