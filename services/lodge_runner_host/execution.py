"""Run a model entrypoint in its own process group with progress parsing and limits."""

from __future__ import annotations

import json
import math
import os
import re
import signal
import subprocess
import threading
import time
from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Any

from .config import TOKEN_ENV_VAR
from .logs import get_logger

log = get_logger(__name__)

PHASE_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,63}$")
METRIC_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_./@:-]{0,127}$")
MAX_STEP = 2**53 - 1
MAX_MESSAGE_CHARS = 2000
STDERR_TAIL_LINES = 50
TIMEOUT = "timeout"
_MAX_LINE_BYTES = 1024 * 1024
_GROUP_POLL_SECONDS = 0.05
_READER_JOIN_SECONDS = 5.0

# The child gets a minimal environment: these names and prefixes only.
_ENV_NAMES = frozenset(
    {
        "PATH", "HOME", "USER", "LOGNAME", "SHELL", "LANG", "LANGUAGE", "TZ", "TERM",
        "TMPDIR", "TEMP", "TMP", "LD_LIBRARY_PATH", "SSL_CERT_FILE", "SSL_CERT_DIR",
        "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE", "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY",
        "http_proxy", "https_proxy", "no_proxy",
    }
)  # fmt: skip
_ENV_PREFIXES = (
    "LC_", "CUDA_", "CUDNN_", "NVIDIA_", "NCCL_", "HF_", "TORCH_", "PYTORCH_",
    "TRITON_", "XDG_", "OMP_", "MKL_", "OPENBLAS_", "TF_",
)  # fmt: skip


def child_environment(environ: Mapping[str, str]) -> dict[str, str]:
    """Build the entrypoint's environment; the runner token is never passed on."""
    env = {
        name: value
        for name, value in environ.items()
        if name in _ENV_NAMES or name.startswith(_ENV_PREFIXES)
    }
    env.pop(TOKEN_ENV_VAR, None)
    env["PYTHONUNBUFFERED"] = "1"
    return env


def parse_metric_points(document: dict[str, Any]) -> tuple[list[dict[str, Any]], list[str]]:
    """Metric points of one stdout line, and a reason for each entry that was refused.

    A line reports ``{"step": 12, "metrics": {"loss": 0.31, "accuracy": 0.9}}``.
    """
    metrics = document.get("metrics")
    if metrics is None:
        return [], []
    step = document.get("step")
    if not isinstance(metrics, dict):
        return [], ["metrics must be an object of name to number"]
    if isinstance(step, bool) or not isinstance(step, int) or not 0 <= step <= MAX_STEP:
        return [], ["metrics need a whole-number step of 0 or more"]
    points: list[dict[str, Any]] = []
    refused: list[str] = []
    for name, value in metrics.items():
        if not isinstance(name, str) or not METRIC_NAME_RE.fullmatch(name):
            refused.append(f"invalid metric name {name!r}")
        elif (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
        ):
            refused.append(f"metric {name!r} is not a finite number")
        else:
            points.append({"name": name, "step": step, "value": float(value)})
    return points, refused


def parse_progress_line(line: str) -> dict[str, Any] | None:
    """Return validated progress fields from a JSON stdout line, or None.

    Only fields present in the line are returned. An invalid phase is dropped,
    percent is clamped to 0..100, and message is limited to the protocol's 2000
    characters (the full line is always logged separately).
    """
    text = line.strip()
    if not text.startswith("{"):
        return None
    try:
        document = json.loads(text)
    except ValueError:
        return None
    if not isinstance(document, dict):
        return None
    update: dict[str, Any] = {}
    phase = document.get("phase")
    if isinstance(phase, str) and PHASE_RE.fullmatch(phase):
        update["phase"] = phase
    percent = document.get("percent")
    if (
        isinstance(percent, (int, float))
        and not isinstance(percent, bool)
        and math.isfinite(percent)
    ):
        update["percent"] = float(min(100.0, max(0.0, percent)))
    message = document.get("message")
    if isinstance(message, str):
        update["message"] = message[:MAX_MESSAGE_CHARS]
    points, refused = parse_metric_points(document)
    if points:
        update["metrics"] = points
    if refused:
        update["metrics_refused"] = refused
    return update or None


@dataclass(frozen=True)
class ExecutionResult:
    exit_code: int | None
    stop_reason: str | None
    stderr_tail: tuple[str, ...]


def _signal_group(pgid: int, signum: int) -> None:
    try:
        os.killpg(pgid, signum)
    except ProcessLookupError:
        pass
    except PermissionError:
        # Every process here runs as our uid, so EPERM means the remaining group
        # members are zombies awaiting their reaper (macOS reports them this way).
        log.debug("process group %d has only exited members left", pgid)


def _group_alive(pgid: int) -> bool:
    try:
        os.killpg(pgid, 0)
    except (ProcessLookupError, PermissionError):
        return False
    return True


def terminate_group(process: subprocess.Popen[bytes], grace_seconds: float) -> None:
    """SIGTERM the whole group, then SIGKILL whatever is left after the grace period."""
    pgid = process.pid
    _signal_group(pgid, signal.SIGTERM)
    deadline = time.monotonic() + grace_seconds
    while time.monotonic() < deadline:
        if process.poll() is not None and not _group_alive(pgid):
            return
        time.sleep(_GROUP_POLL_SECONDS)
    log.warning("entrypoint did not exit within %.0fs of SIGTERM; sending SIGKILL", grace_seconds)
    _signal_group(pgid, signal.SIGKILL)
    process.wait()


def _read_lines(stream: IO[bytes]) -> Any:
    while raw := stream.readline(_MAX_LINE_BYTES):
        yield raw.decode("utf-8", errors="replace").rstrip("\r\n")


class _ConsoleLog:
    """The entrypoint's stdout and stderr lines, in arrival order, in one file."""

    def __init__(self, path: Path | None) -> None:
        self._lock = threading.Lock()
        self._handle = path.open("ab") if path is not None else None

    def write(self, line: str) -> None:
        if self._handle is not None:
            with self._lock:
                try:
                    self._handle.write(line.encode("utf-8", errors="replace") + b"\n")
                    self._handle.flush()
                except ValueError:
                    pass  # a reader that outlived the run found the log already closed

    def close(self) -> None:
        if self._handle is not None:
            self._handle.close()


def _pump_stdout(
    stream: IO[bytes], on_progress: Callable[[dict[str, Any]], None], console: _ConsoleLog
) -> None:
    for line in _read_lines(stream):
        log.info("entrypoint stdout: %s", line)
        console.write(line)
        update = parse_progress_line(line)
        if update is not None:
            on_progress(update)


def _pump_stderr(stream: IO[bytes], tail: deque[str], console: _ConsoleLog) -> None:
    for line in _read_lines(stream):
        log.info("entrypoint stderr: %s", line)
        console.write(line)
        tail.append(line)


def run_entrypoint(
    command: list[str],
    *,
    cwd: Path,
    env: dict[str, str],
    max_runtime_seconds: float,
    grace_seconds: float,
    poll_seconds: float,
    stop_reason: Callable[[], str | None],
    on_progress: Callable[[dict[str, Any]], None],
    console_log: Path | None = None,
) -> ExecutionResult:
    """Run `command` to completion, a stop request, or the wall-clock limit.

    The child is the leader of a new session, so the whole tree it spawns can be
    signalled as one group. No member of the group survives this call.
    """
    tail: deque[str] = deque(maxlen=STDERR_TAIL_LINES)
    console = _ConsoleLog(console_log)
    process = subprocess.Popen(
        command,
        cwd=cwd,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True,
        close_fds=True,
    )
    log.info("entrypoint started (pid %d)", process.pid)
    assert process.stdout is not None and process.stderr is not None
    readers = [
        threading.Thread(
            target=_pump_stdout, args=(process.stdout, on_progress, console), daemon=True
        ),
        threading.Thread(target=_pump_stderr, args=(process.stderr, tail, console), daemon=True),
    ]
    reason: str | None = None
    try:
        for reader in readers:
            reader.start()
        deadline = time.monotonic() + max_runtime_seconds
        while True:
            try:
                process.wait(timeout=poll_seconds)
                break
            except subprocess.TimeoutExpired:
                pass
            reason = stop_reason()
            if reason is None and time.monotonic() >= deadline:
                reason = TIMEOUT
            if reason is not None:
                log.warning("stopping entrypoint process group: %s", reason)
                terminate_group(process, grace_seconds)
                break
    finally:
        # Reap leftovers: grandchildren that outlived the leader, or the leader
        # itself when this frame is unwinding from an exception.
        _signal_group(process.pid, signal.SIGKILL)
        if process.poll() is None:
            process.wait()
        for reader, stream in zip(readers, (process.stdout, process.stderr), strict=True):
            if reader.ident is not None:
                reader.join(timeout=_READER_JOIN_SECONDS)
            if reader.is_alive():
                log.warning("entrypoint output pipe still open after exit; leaving reader")
            else:
                stream.close()
    console.close()
    log.info("entrypoint finished with exit code %s", process.returncode)
    return ExecutionResult(
        exit_code=process.returncode, stop_reason=reason, stderr_tail=tuple(tail)
    )
