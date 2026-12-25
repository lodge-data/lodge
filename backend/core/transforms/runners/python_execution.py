"""Subprocess execution and output loading for Python transforms."""

from __future__ import annotations

import logging
import shutil
import signal
import subprocess
import uuid
from pathlib import Path
from typing import Any, Optional

from backend.core.transforms.execution.sql import TransformExecutionError
from backend.core.transforms.runners.errors import (
    STRUCTURED_ERROR_EXIT_CODES,
    RunnerError,
    format_user_error,
    read_runner_error,
    system_error_detail,
)
from backend.core.transforms.runners.python_subprocess import run_python_subprocess

logger = logging.getLogger(__name__)


def _runner_exit_detail(returncode: int) -> RunnerError:
    signal_number = -returncode if returncode < 0 else returncode - 128
    if signal_number > 0:
        try:
            signal_name = signal.Signals(signal_number).name
        except ValueError:
            signal_name = "RunnerSignal"
        return {
            "exception_type": signal_name,
            "failure_stage": "runner_signal",
            "frames": [],
        }
    return {
        "exception_type": "RunnerExit",
        "failure_stage": "runner_execution",
        "error_code": f"EXIT_{returncode}",
        "frames": [],
    }


def run_python_source_in_subprocess(
    *,
    transform_id: uuid.UUID,
    source_code: str,
    tmpdir: Path,
    runner_source: Path,
    inputs_path: Path,
    timeout_seconds: int,
    memory_mb: int,
    cpu_seconds: int,
    file_mb: int,
    proc_cap: int,
    output_row_cap: int,
    output_col_cap: int,
    meter_extras: dict[str, Optional[int]],
    error_cls: type[TransformExecutionError],
    timeout_message: str,
    output_bad_message: str,
    output_too_large_message: str,
    exec_failed_message: str,
    exit_code_messages: dict[int, str],
) -> Any:
    runner_path = tmpdir / "_python_runner.py"
    shutil.copyfile(runner_source, runner_path)

    source_path = tmpdir / "source.py"
    source_path.write_text(source_code)
    output_path = tmpdir / "output.parquet"
    error_path = tmpdir / "error.json"

    try:
        completed = run_python_subprocess(
            runner_path=runner_path,
            output_path=output_path,
            source_path=source_path,
            inputs_path=inputs_path,
            error_path=error_path,
            timeout_seconds=timeout_seconds,
            memory_mb=memory_mb,
            cpu_seconds=cpu_seconds,
            file_mb=file_mb,
            proc_cap=proc_cap,
        )
    except subprocess.TimeoutExpired as exc:
        logger.warning(
            "python transform %s exceeded wall-clock timeout=%ds",
            transform_id,
            timeout_seconds,
        )
        raise error_cls(timeout_message) from exc
    except OSError as exc:
        logger.exception("failed to spawn python runner for transform %s", transform_id)
        raise error_cls(
            format_user_error(exec_failed_message, system_error_detail(exc, "runner_start"))
        ) from exc

    meter_extras["runner_exit_code"] = completed.returncode
    if output_path.exists():
        meter_extras["output_bytes"] = output_path.stat().st_size

    if completed.returncode != 0:
        logger.warning(
            "python transform %s runner exit=%s stderr=%r",
            transform_id,
            completed.returncode,
            completed.stderr[-2048:] if completed.stderr else "",
        )
        prefix = exit_code_messages.get(completed.returncode, exec_failed_message)
        if completed.returncode in STRUCTURED_ERROR_EXIT_CODES:
            detail = read_runner_error(error_path)
        else:
            detail = _runner_exit_detail(completed.returncode)
        if detail is None:
            detail = _runner_exit_detail(completed.returncode)
        raise error_cls(format_user_error(prefix, detail))

    if not output_path.exists() or output_path.stat().st_size == 0:
        raise error_cls(
            format_user_error(
                output_bad_message,
                system_error_detail("MissingTransformOutput", "output_validation"),
            )
        )

    try:
        import pandas as pd

        output_df = pd.read_parquet(output_path, engine="pyarrow")
    except Exception as exc:
        logger.exception(
            "failed to read python transform %s output parquet",
            transform_id,
        )
        raise error_cls(
            format_user_error(output_bad_message, system_error_detail(exc, "output_read"))
        ) from exc

    if len(output_df.index) > output_row_cap or len(output_df.columns) > output_col_cap:
        logger.warning(
            "python transform %s output exceeded caps: rows=%d cols=%d",
            transform_id,
            len(output_df.index),
            len(output_df.columns),
        )
        raise error_cls(output_too_large_message)

    return output_df


__all__ = ["run_python_source_in_subprocess"]
