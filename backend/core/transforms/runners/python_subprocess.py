"""Subprocess launcher for sandboxed Python transforms."""

from __future__ import annotations

import functools
import logging
import subprocess
import sys
from pathlib import Path

import backend.core.sandbox.os_launch as os_launch
from backend.core.transforms.runners.errors import (
    OUT_OF_MEMORY_EXCEPTIONS,
    STRUCTURED_ERROR_EXIT_CODES,
    read_runner_error,
)

logger = logging.getLogger(__name__)

# Returned when no OS sandbox can be established: a non-zero, non
# user-attributable exit so callers surface it as an operational failure
# instead of running the transform unconfined.
_SANDBOX_UNAVAILABLE_EXIT = 126


def run_python_subprocess(
    *,
    runner_path: Path,
    output_path: Path,
    source_path: Path,
    inputs_path: Path,
    error_path: Path,
    timeout_seconds: int,
    memory_mb: int,
    cpu_seconds: int,
    file_mb: int,
    proc_cap: int,
) -> subprocess.CompletedProcess:
    """Run the runner; if it runs out of memory, run it once more at the
    configured ceiling.

    The per-run limit is an estimate from input size, and input size says
    nothing about what the code builds. A wrong estimate must not fail a run
    the host has room for, on any path that runs transform code (pipeline,
    Test, debug).
    """
    from backend.config import settings

    launch = functools.partial(
        _launch,
        runner_path=runner_path,
        output_path=output_path,
        source_path=source_path,
        inputs_path=inputs_path,
        error_path=error_path,
        timeout_seconds=timeout_seconds,
        cpu_seconds=cpu_seconds,
        file_mb=file_mb,
        proc_cap=proc_cap,
    )
    completed = launch(memory_mb=memory_mb)
    ceiling_mb = int(settings.transform_runner_max_memory_mb)
    if ceiling_mb <= memory_mb or not ran_out_of_memory(completed, error_path):
        return completed
    logger.warning(
        "python runner ran out of memory at %d MB; retrying at %d MB", memory_mb, ceiling_mb
    )
    output_path.unlink(missing_ok=True)
    error_path.unlink(missing_ok=True)
    return launch(memory_mb=ceiling_mb)


def ran_out_of_memory(completed: subprocess.CompletedProcess, error_path: Path) -> bool:
    """Whether the runner failed because it hit its address-space limit."""
    if completed.returncode not in STRUCTURED_ERROR_EXIT_CODES:
        return False
    detail = read_runner_error(error_path)
    return detail is not None and detail.get("exception_type") in OUT_OF_MEMORY_EXCEPTIONS


def _launch(
    *,
    runner_path: Path,
    output_path: Path,
    source_path: Path,
    inputs_path: Path,
    error_path: Path,
    timeout_seconds: int,
    memory_mb: int,
    cpu_seconds: int,
    file_mb: int,
    proc_cap: int,
) -> subprocess.CompletedProcess:
    """Invoke the runner inside the strongest available OS sandbox.

    The runner script, its staged inputs, and its outputs all live under
    ``runner_path.parent`` (the caller's ``TemporaryDirectory``), which is the
    only writable path inside the jail. Fails closed: if no sandbox can be
    established the runner is never started and a non-zero result is returned,
    rather than executing transform code with the host filesystem and network
    exposed (the prior behaviour silently fell back to no isolation).
    """

    # Strip PYTHONPATH entirely. The runner is a self-contained
    # script that imports stdlib + pandas; no need for the app
    # tree.
    minimal_env = {
        "PYTHONDONTWRITEBYTECODE": "1",
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "MALLOC_CONF": "background_thread:false,narenas:1",
        "ARROW_DEFAULT_MEMORY_POOL": "system",
        "OPENBLAS_NUM_THREADS": "1",
        "BLIS_NUM_THREADS": "1",
        "OMP_NUM_THREADS": "1",
        "MKL_NUM_THREADS": "1",
        "NUMEXPR_NUM_THREADS": "1",
        "VECLIB_MAXIMUM_THREADS": "1",
        "ARROW_NUM_THREADS": "1",
        "PYARROW_NUM_THREADS": "1",
        "RAYON_NUM_THREADS": "1",
    }
    runner_args = [
        sys.executable,
        str(runner_path),
        "--output",
        str(output_path),
        "--source",
        str(source_path),
        "--inputs",
        str(inputs_path),
        "--error",
        str(error_path),
        "--memory-mb",
        str(memory_mb),
        "--cpu-seconds",
        str(cpu_seconds),
        "--file-mb",
        str(file_mb),
        "--proc-cap",
        str(proc_cap),
    ]
    writable_root = runner_path.parent
    try:
        return os_launch.run_sandboxed_subprocess(
            runner_args,
            writable_root=writable_root,
            workdir=writable_root,
            env=minimal_env,
            timeout=timeout_seconds,
        )
    except os_launch.SandboxUnavailableError as exc:
        logger.error("python transform refused: %s", exc)
        return subprocess.CompletedProcess(
            args=runner_args,
            returncode=_SANDBOX_UNAVAILABLE_EXIT,
            stdout="",
            stderr=str(exc),
        )
