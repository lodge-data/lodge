"""Bounded lifecycle helpers for Isaac executor process groups."""

from __future__ import annotations

import os
import signal
import subprocess
import time


def stop_process_group(process: subprocess.Popen[bytes]) -> None:
    """Stop only the executor's process group, escalating after a grace period."""
    try:
        os.killpg(process.pid, signal.SIGTERM)
    except ProcessLookupError:
        if process.poll() is None:
            try:
                process.terminate()
            except ProcessLookupError:
                pass
        process.wait(timeout=5)
        return
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        process.wait(timeout=5)


def enforce_process_deadline(
    process: subprocess.Popen[bytes] | None,
    *,
    started_at: float | None,
    timeout_seconds: float,
) -> bool:
    """Stop a live executor after its bounded wall-clock runtime expires."""
    if (
        process is None
        or process.poll() is not None
        or started_at is None
        or time.monotonic() - started_at < timeout_seconds
    ):
        return False
    stop_process_group(process)
    return True


__all__ = ["enforce_process_deadline", "stop_process_group"]
