"""Sandboxed subprocess execution for function source code."""

from __future__ import annotations

import json
import logging
import math
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TypedDict

import backend.core.functions._function_rows as _function_rows
import backend.core.functions._function_runner as _function_runner
import backend.core.sandbox.os_launch as os_launch
from backend.core.transforms.runners.errors import (
    STRUCTURED_ERROR_EXIT_CODES,
    format_user_error,
    read_runner_error,
)
from backend.models.automation import Function
from backend.modules.managed_pipelines.function_inputs import (
    STAGE_BLOB_KEY as _STAGE_BLOB_KEY,
)
from backend.modules.managed_pipelines.function_staged_tables import (
    STAGE_TABLE_KEY as _STAGE_TABLE_KEY,
)
from backend.modules.managed_pipelines.function_staged_tables import (
    StagedTables,
)
from backend.modules.managed_pipelines.service import ManagedPipelineValidationError
from backend.modules.object_storage import project_storage_scope
from backend.modules.object_storage.factory import get_object_storage

logger = logging.getLogger(__name__)

_RUNNER_SOURCE = Path(_function_runner.__file__).resolve()
_ROWS_SOURCE = Path(_function_rows.__file__).resolve()
_EXIT_CODE_MESSAGES = {
    2: "source must define `def run(context): ...`",
    3: "run() must return a dict manifest",
    4: "user code raised an exception",
    5: "function execution failed",
}
_MAX_MANIFEST_BYTES = 40 * 1024 * 1024
# Streamed outputs (emit_output) live in a separate NDJSON file that the runtime
# reads after the run, so a large fan-out (one document per page) is not bounded
# by the 40MB single-manifest cap. This ceiling bounds the NDJSON file itself.
_MAX_STREAMED_OUTPUTS_BYTES = 512 * 1024 * 1024


class _SandboxOptions(TypedDict, total=False):
    require_bwrap: bool
    cancel_event: threading.Event


@dataclass(frozen=True)
class _RunnerLimits:
    """Resource limits for one function run, kept to explain a run they stop."""

    memory_mb: int
    file_mb: int
    cpu_seconds: int
    timeout_seconds: int

    def args(self) -> list[str]:
        return [
            "--memory-mb",
            str(self.memory_mb),
            "--file-mb",
            str(self.file_mb),
            "--cpu-seconds",
            str(self.cpu_seconds),
        ]


def _runner_signal_message(returncode: int, *, name: str, limits: _RunnerLimits) -> str | None:
    """Say in plain words which limit stopped the function, and what to change."""
    signal_number = -returncode if returncode < 0 else returncode - 128
    if signal_number <= 0:
        return None
    try:
        signal_name = signal.Signals(signal_number).name
    except ValueError:
        return None
    if signal_number == signal.SIGXCPU:
        return (
            f"{name} used all {limits.cpu_seconds} seconds of processing time a run is "
            "allowed and was stopped. Make it do less work per run, for example by "
            "processing fewer rows or days at a time."
        )
    if signal_number == signal.SIGXFSZ:
        return (
            f"{name} tried to write more than the {limits.file_mb} MB a run is allowed "
            "and was stopped. Make it write smaller outputs."
        )
    if signal_number == signal.SIGKILL:
        return (
            f"{name} was stopped by the system before it finished, most often because it "
            f"needed more than the {limits.memory_mb} MB of memory a run is allowed. "
            "Make it hold less data in memory at once."
        )
    logger.warning("function %s runner stopped by %s", name, signal_name)
    return f"{name} stopped unexpectedly before it finished."


def _input_mb(input_bytes: int) -> int:
    """Whole megabytes of input, so a small context keeps the base budget."""
    return input_bytes // (1024 * 1024)


def _runner_limits(
    input_bytes: int, *, package_backed: bool = False, cpu_floor: int = 30
) -> _RunnerLimits:
    """Resource limits for the function runner, scaled to everything it reads.

    ``input_bytes`` covers both staged files and the context JSON, which carries
    every DataTable input's rows inline: a function fed a large table does as
    much parsing as one fed a large staged file, so both size the budget.

    The runner's default RLIMIT_FSIZE is 32MB, but the runtime accepts a manifest
    up to ``_MAX_MANIFEST_BYTES`` (40MB) and streamed outputs up to
    ``_MAX_STREAMED_OUTPUTS_BYTES`` (512MB), so the default write limit would
    kill a legitimate large output with ``EFBIG`` before the runtime cap is
    reached. ``file_mb`` always covers the streamed-outputs ceiling.
    """
    # File write must always cover the largest output the runtime will accept,
    # plus a margin for the manifest and NDJSON framing.
    output_ceiling_mb = math.ceil(_MAX_STREAMED_OUTPUTS_BYTES / (1024 * 1024)) + 16
    input_mb = _input_mb(input_bytes)
    # Scientific wheels reserve substantially more virtual address space than
    # the interpreter alone, even for small computations. Keep the existing
    # ceiling while allowing approved package environments enough headroom.
    minimum_memory_mb = 2048 if package_backed else 512
    return _RunnerLimits(
        memory_mb=min(4096, max(minimum_memory_mb, 256 + input_mb * 8)),
        file_mb=min(1024, max(output_ceiling_mb, input_mb * 2)),
        cpu_seconds=max(_runner_cpu_seconds(input_mb), cpu_floor),
        timeout_seconds=max(_runner_timeout_seconds(input_mb), cpu_floor),
    )


def _runner_cpu_seconds(input_mb: int) -> int:
    """CPU-time limit (RLIMIT_CPU) for the runner, scaled to input size.

    A gzipped input expands several-fold on read and every record is parsed and
    emitted (text extraction over a large corpus is CPU-bound), so the CPU budget
    must grow generously with input size. Capped to keep a runaway bounded. A
    function with under 1MB of input keeps the 30s budget.
    """
    return min(900, max(30, 30 + input_mb * 16))


def _runner_timeout_seconds(input_mb: int) -> int:
    """Wall-clock timeout for the runner subprocess, scaled to input size.

    Tracks the CPU budget (same per-MB slope) but stays above it, so a CPU-bound
    runaway trips the cleaner RLIMIT_CPU first while a legitimately long parse of
    a large input still gets the wall-clock headroom it needs (download +
    decompress + emit). A function with under 1MB of input keeps 45s.
    """
    return min(1080, max(45, 45 + input_mb * 16))


def _stage_input_blobs(context: dict[str, Any], tmpdir: Path) -> int:
    """Materialize large (non-inlined) blob inputs as files under ``inputs/``.

    function_inputs marks blobs over the inline threshold with a ``_stage_blob``
    instruction instead of base64. Here we fetch each one and write it to
    ``<tmpdir>/inputs/<filename>`` (the function's cwd is ``tmpdir``), then
    replace the marker with a ``staged_path`` the function opens directly. This
    keeps large files out of the context JSON entirely. Returns the total number
    of staged bytes so the caller can size the runner's resource limits.
    """
    inputs = context.get("inputs")
    if not isinstance(inputs, list):
        return 0
    inputs_dir = tmpdir / "inputs"
    used_names: set[str] = set()
    staged_bytes = 0
    for entry in inputs:
        if not isinstance(entry, dict):
            continue
        marker = entry.pop(_STAGE_BLOB_KEY, None)
        if not isinstance(marker, dict):
            continue
        blob_key = marker.get("blob_key")
        if not isinstance(blob_key, str) or not blob_key:
            continue
        filename = _safe_staged_filename(marker.get("filename"), used_names)
        used_names.add(filename)
        inputs_dir.mkdir(parents=True, exist_ok=True)
        try:
            content = get_object_storage().get(blob_key)
        except Exception as exc:  # noqa: BLE001
            raise ManagedPipelineValidationError("staged input blob is unavailable") from exc
        target = inputs_dir / filename
        target.write_bytes(content)
        staged_bytes += len(content)
        # Relative path: the function runs with cwd == tmpdir.
        entry["staged_path"] = f"inputs/{filename}"
    return staged_bytes


def _stage_input_tables(
    context: dict[str, Any], tmpdir: Path, staged_tables: StagedTables
) -> tuple[dict[str, dict[str, str]], int]:
    """Move the run's staged tables into the sandbox directory.

    Returns, by input position, the files the runner opens as that input's
    ``rows``, and the total bytes so the caller can size the limits. A marker
    naming no table of this run is dropped.
    """
    files: dict[str, dict[str, str]] = {}
    staged_bytes = 0
    for index, entry in enumerate(context.get("inputs") or []):
        if not isinstance(entry, dict):
            continue
        marker = entry.pop(_STAGE_TABLE_KEY, None)
        table = staged_tables.get(marker.get("name")) if isinstance(marker, dict) else None
        if table is None:
            continue
        for path in (table.rows_path, table.offsets_path):
            shutil.move(path, tmpdir / path.name)
        files[str(index)] = {"rows": table.rows_path.name, "offsets": table.offsets_path.name}
        staged_bytes += table.size_bytes
    return files, staged_bytes


def _safe_staged_filename(raw: Any, used: set[str]) -> str:
    base = (
        "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in str(raw or "").strip()).strip(
            "._"
        )
        or "input.bin"
    )
    name = base
    suffix = 2
    while name in used:
        name = f"{suffix}_{base}"
        suffix += 1
    return name


def _execute_function_subprocess(
    function: Function,
    context: dict[str, Any],
    allowed_import_roots: set[str],
    *,
    source_code: str | None = None,
    package_path: Path | None = None,
    cancel_event: threading.Event | None = None,
    runtime_seconds: int | None = None,
    staged_tables: StagedTables | None = None,
) -> dict[str, Any]:
    """Run the function in the sandbox; ``source_code`` overrides the stored source."""
    if runtime_seconds is not None and (
        isinstance(runtime_seconds, bool)
        or not isinstance(runtime_seconds, int)
        or not 45 <= runtime_seconds <= 420
    ):
        raise ManagedPipelineValidationError("function runtime must be between 45 and 420 seconds")
    with tempfile.TemporaryDirectory(prefix=f"function-{function.id}-") as tmp:
        tmpdir = Path(tmp)
        runner_path = tmpdir / "_function_runner.py"
        shutil.copyfile(_RUNNER_SOURCE, runner_path)
        source_path = tmpdir / "source.py"
        context_path = tmpdir / "context.json"
        allowed_imports_path = tmpdir / "allowed_imports.json"
        output_path = tmpdir / "manifest.json"
        error_path = tmpdir / "error.json"
        streamed_outputs_path = tmpdir / "outputs.ndjson"
        source = function.source_code if source_code is None else source_code
        source_path.write_text(source, encoding="utf-8")
        # Scoped to the function's project: a scheduled run has no ambient
        # storage scope, and tenant-prefixed storage fails closed without one.
        with project_storage_scope(function.tenant_id, function.project_id):
            staged_bytes = _stage_input_blobs(context, tmpdir)
        table_files: dict[str, dict[str, str]] = {}
        if staged_tables:
            table_files, table_bytes = _stage_input_tables(context, tmpdir, staged_tables)
            staged_bytes += table_bytes
        context_json = json.dumps(context)
        context_path.write_text(context_json, encoding="utf-8")
        # json.dumps escapes non-ASCII, so its length is its encoded size. The
        # string can hold every input table's rows; drop it before the run.
        input_bytes = staged_bytes + len(context_json)
        del context_json
        limits = _runner_limits(
            input_bytes,
            package_backed=package_path is not None,
            cpu_floor=runtime_seconds or 30,
        )
        allowed_imports_path.write_text(
            json.dumps(sorted(allowed_import_roots)),
            encoding="utf-8",
        )
        runner_args = [
            sys.executable,
            str(runner_path),
            "--source",
            str(source_path),
            "--context",
            str(context_path),
            "--output",
            str(output_path),
            "--allowed-imports",
            str(allowed_imports_path),
            "--error",
            str(error_path),
            "--streamed-outputs",
            str(streamed_outputs_path),
            *limits.args(),
        ]
        if table_files:
            shutil.copyfile(_ROWS_SOURCE, tmpdir / _ROWS_SOURCE.name)
            staged_rows_path = tmpdir / "staged_rows.json"
            staged_rows_path.write_text(json.dumps(table_files), encoding="utf-8")
            runner_args.extend(["--staged-rows", str(staged_rows_path)])
        if package_path is not None:
            staged_packages = tmpdir / "site-packages"
            shutil.copytree(package_path, staged_packages)
            runner_args.extend(["--package-dir", str(staged_packages)])
        env = {
            "PYTHONDONTWRITEBYTECODE": "1",
            "PATH": "/usr/local/bin:/usr/bin:/bin",
            "LANG": "C.UTF-8",
            "LC_ALL": "C.UTF-8",
            # A thread per core would exhaust the run's memory limit on large machines.
            "OPENBLAS_NUM_THREADS": "1",
            "OMP_NUM_THREADS": "1",
            "MKL_NUM_THREADS": "1",
        }
        options: _SandboxOptions = {}
        if package_path is not None:
            options["require_bwrap"] = True
        if cancel_event is not None:
            options["cancel_event"] = cancel_event
        name = function.name or "The function"
        try:
            completed = _run_function_subprocess(
                runner_args, env, workdir=tmpdir, timeout=limits.timeout_seconds, **options
            )
        except subprocess.TimeoutExpired as exc:
            raise ManagedPipelineValidationError(
                f"{name} ran longer than the {limits.timeout_seconds} seconds a run is "
                "allowed and was stopped. Make it do less work per run."
            ) from exc
        if completed.returncode != 0:
            logger.warning(
                "function %s runner exit=%s stderr=%r",
                function.id,
                completed.returncode,
                completed.stderr[-2048:] if completed.stderr else "",
            )
            detail = (
                read_runner_error(error_path)
                if completed.returncode in STRUCTURED_ERROR_EXIT_CODES
                else None
            )
            signal_message = _runner_signal_message(completed.returncode, name=name, limits=limits)
            if detail is None and signal_message is not None:
                raise ManagedPipelineValidationError(signal_message)
            message = _EXIT_CODE_MESSAGES.get(completed.returncode, "function execution failed")
            raise ManagedPipelineValidationError(format_user_error(message, detail))
        if not output_path.exists() or output_path.stat().st_size == 0:
            raise ManagedPipelineValidationError("function produced no manifest")
        if output_path.stat().st_size > _MAX_MANIFEST_BYTES:
            raise ManagedPipelineValidationError("function manifest is too large")
        manifest = _load_manifest_file(output_path)
        # Streamed outputs (emit_output) live in a separate NDJSON file so they
        # never inflate the manifest. Read them inside the tempdir lifetime and
        # append to the manifest's outputs so downstream materialization handles
        # both paths uniformly. Each output is still bounded by the per-output
        # size cap; the NDJSON itself is bounded by _MAX_STREAMED_OUTPUTS_BYTES.
        _merge_streamed_outputs(manifest, streamed_outputs_path)
    return manifest


def _merge_streamed_outputs(manifest: dict[str, Any], streamed_path: Path) -> None:
    if not streamed_path.exists() or streamed_path.stat().st_size == 0:
        return
    if streamed_path.stat().st_size > _MAX_STREAMED_OUTPUTS_BYTES:
        raise ManagedPipelineValidationError("function streamed outputs are too large")
    outputs = manifest.get("outputs")
    if not isinstance(outputs, list):
        outputs = []
        manifest["outputs"] = outputs
    with streamed_path.open("r", encoding="utf-8") as handle:
        for line_number, raw in enumerate(handle, start=1):
            raw = raw.strip()
            if not raw:
                continue
            try:
                output = json.loads(raw)
            except json.JSONDecodeError as exc:
                raise ManagedPipelineValidationError(
                    f"streamed output line {line_number} is invalid JSON"
                ) from exc
            if not isinstance(output, dict):
                raise ManagedPipelineValidationError(
                    f"streamed output line {line_number} must be an object"
                )
            outputs.append(output)


def _run_function_subprocess(
    runner_args: list[str],
    env: dict[str, str],
    *,
    workdir: Path,
    timeout: int = 45,
    require_bwrap: bool = False,
    cancel_event: threading.Event | None = None,
) -> subprocess.CompletedProcess[str]:
    # The whole function tempdir is the only writable path inside the jail:
    # the runner reads source/context/allowed-imports from it and writes the
    # manifest + error file back. A host with no working OS sandbox fails
    # closed here rather than running generated function code unconfined.
    try:
        options: _SandboxOptions = {}
        if require_bwrap:
            options["require_bwrap"] = True
        if cancel_event is not None:
            options["cancel_event"] = cancel_event
        return os_launch.run_sandboxed_subprocess(
            runner_args,
            writable_root=workdir,
            workdir=workdir,
            env=env,
            timeout=timeout,
            **options,
        )
    except os_launch.SandboxExecutionCancelled as exc:
        raise ManagedPipelineValidationError("function execution cancelled") from exc
    except os_launch.SandboxUnavailableError as exc:
        raise ManagedPipelineValidationError(
            "function sandboxing is unavailable; generated function "
            "code cannot run without an isolated namespace"
        ) from exc


def _load_manifest_file(output_path: Path) -> dict[str, Any]:
    try:
        manifest = json.loads(output_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ManagedPipelineValidationError("function manifest is invalid") from exc
    if not isinstance(manifest, dict):
        raise ManagedPipelineValidationError("function manifest must be an object")
    return _json_safe(manifest)


def _json_safe(value: Any) -> Any:
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, list):
        return [_json_safe(item) for item in value]
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    return value
