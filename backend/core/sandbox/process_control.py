"""Cancellation-safe subprocess ownership for sandboxed execution."""

from __future__ import annotations

import contextlib
import os
import signal
import subprocess
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path


class SandboxExecutionCancelled(RuntimeError):
    """Raised after a sandboxed process tree has been terminated on cancellation."""


def _terminate_process_tree(process: subprocess.Popen[str]) -> tuple[str, str]:
    """Terminate the isolated process group and collect its remaining output."""
    if process.poll() is None:
        try:
            os.killpg(process.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        except OSError:
            with contextlib.suppress(ProcessLookupError):
                process.terminate()
    try:
        return process.communicate(timeout=1.0)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        except OSError:
            with contextlib.suppress(ProcessLookupError):
                process.kill()
        return process.communicate()


def run_cancellable_subprocess(
    command: list[str],
    *,
    cwd: str,
    env: dict[str, str],
    timeout: int,
    cancel_event: threading.Event | None = None,
    cancel_requested: Callable[[], bool] | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run one isolated command without ever orphaning it on cancellation."""
    process = subprocess.Popen(  # noqa: S603 - no shell, controlled args
        command,
        cwd=cwd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
        text=True,
        start_new_session=True,
    )
    deadline = time.monotonic() + timeout
    try:
        while True:
            if (cancel_event is not None and cancel_event.is_set()) or (
                cancel_requested is not None and cancel_requested()
            ):
                _terminate_process_tree(process)
                raise SandboxExecutionCancelled("sandbox execution cancelled")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                stdout, stderr = _terminate_process_tree(process)
                raise subprocess.TimeoutExpired(
                    cmd=command,
                    timeout=timeout,
                    output=stdout,
                    stderr=stderr,
                )
            try:
                stdout, stderr = process.communicate(timeout=min(0.1, remaining))
            except subprocess.TimeoutExpired:
                continue
            return subprocess.CompletedProcess(
                args=command,
                returncode=process.returncode,
                stdout=stdout,
                stderr=stderr,
            )
    finally:
        if process.poll() is None:
            _terminate_process_tree(process)


@contextmanager
def mirror_cancel_event(
    cancel_event: threading.Event | None,
    marker_path: Path,
) -> Iterator[None]:
    """Mirror a process-local event into the sandbox runner's shared job dir."""
    watcher_done = threading.Event()

    def watch() -> None:
        while not watcher_done.wait(0.05):
            if cancel_event is not None and cancel_event.is_set():
                marker_path.touch(exist_ok=True)
                return

    watcher: threading.Thread | None = None
    if cancel_event is not None:
        watcher = threading.Thread(target=watch, daemon=True)
        watcher.start()
    try:
        yield
    finally:
        watcher_done.set()
        if watcher is not None:
            watcher.join(timeout=1)
