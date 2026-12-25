"""Bound a capture's entire process tree, including stalled browser cleanup."""

from __future__ import annotations

import os
import signal
import subprocess
import time
from pathlib import Path

CAPTURE_TIMEOUT_SECONDS = 90
MEMORY_STALL_SECONDS = 3


def memory_stall_seconds() -> float:
    """Cgroup full-pressure time measures reclaim stalls even without swap."""
    path = Path("/sys/fs/cgroup/memory.pressure")
    if not path.exists():
        return 0.0
    for line in path.read_text().splitlines():
        if line.startswith("full "):
            return int(dict(field.split("=") for field in line.split()[1:])["total"]) / 1e6
    raise RuntimeError("Missing full memory-pressure counter")


def run_capture(command: list[str], payload: str) -> None:
    started = time.monotonic()
    stalled = memory_stall_seconds()
    process = subprocess.Popen(command, stdin=subprocess.PIPE, text=True, start_new_session=True)
    try:
        assert process.stdin is not None
        process.stdin.write(payload)
        process.stdin.close()
        while process.poll() is None:
            if time.monotonic() - started >= CAPTURE_TIMEOUT_SECONDS:
                raise TimeoutError("Capture exceeded its wall-clock deadline")
            if memory_stall_seconds() - stalled >= MEMORY_STALL_SECONDS:
                raise TimeoutError("Capture exceeded its memory-reclaim stall budget")
            time.sleep(0.25)
        if process.returncode:
            raise RuntimeError(f"Capture process exited with status {process.returncode}")
    finally:
        # Playwright cleanup itself can hang. The worker owns this new session;
        # killing only its process group also removes orphaned browser children.
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        process.wait()
