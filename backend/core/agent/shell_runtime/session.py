"""Execute one command in the persistent conversation sandbox."""

from __future__ import annotations

import json
import os

# Imported only to catch the sandbox launcher's concrete timeout type.
import subprocess  # nosec B404
import sys
import threading
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from backend.core.agent.run_python.session_packages import staged_session_packages
from backend.core.agent.run_python.session_storage import branch_session_workdir
from backend.core.agent.shell_runtime.deadline import ApprovalAwareDeadline, DeadlineCancellation
from backend.core.agent.shell_runtime.limits import STDERR_PREVIEW_CHARS, STDOUT_PREVIEW_CHARS
from backend.core.agent.shell_runtime.runtime_files import stage_runtime_files
from backend.core.agent.shell_runtime.sandbox_files import (
    UnsafeSandboxPath,
    open_regular_file,
    regular_file_size,
)
from backend.core.sandbox import os_launch
from backend.core.sandbox.process_control import SandboxExecutionCancelled

WALL_CLOCK_SECONDS = 360
MEMORY_MB = 2048
CPU_SECONDS = 240
FILE_MB = 256
# A boundary further back than this share of the preview costs too much
# content; the cut then falls mid-line and says so.
_MIN_BOUNDARY_SHARE = 0.75
# Capability result files listed per command; the per-command index is complete.
MAX_LISTED_CAPABILITY_RESULTS = 20
# The sandbox writes the index; the host reads at most this much of it.
MAX_INDEX_READ_BYTES = 1024 * 1024
_CAPABILITY_NAME_CHARS = 200
# Bound the total additional wall time even if a command repeatedly prompts.
MAX_APPROVAL_WAIT_SECONDS = 600


def shell_workdir(conversation_id: uuid.UUID, branch_namespace: str) -> Path:
    return branch_session_workdir(conversation_id, branch_namespace)


def execute_command(
    *,
    conversation_id: uuid.UUID,
    branch_namespace: str,
    command: str,
    schemas: list[dict],
    socket_path: Path,
    timeout_seconds: int,
    cancel_event: threading.Event | None = None,
    deadline: ApprovalAwareDeadline | None = None,
) -> dict[str, Any]:
    workdir = shell_workdir(conversation_id, branch_namespace)
    with staged_session_packages(conversation_id, workdir) as (package_path, _roots):
        return _execute_command(
            workdir=workdir,
            package_path=package_path,
            command=command,
            schemas=schemas,
            socket_path=socket_path,
            timeout_seconds=timeout_seconds,
            cancel_event=cancel_event,
            deadline=deadline,
        )


def _execute_command(
    *,
    workdir: Path,
    package_path: Path | None,
    command: str,
    schemas: list[dict],
    socket_path: Path,
    timeout_seconds: int,
    cancel_event: threading.Event | None,
    deadline: ApprovalAwareDeadline | None,
) -> dict[str, Any]:
    session_dir = workdir.parent
    runner_dir = session_dir / "runtime"
    runner_dir.mkdir(parents=True, exist_ok=True)
    sdk_version = stage_runtime_files(runner_dir, schemas)
    sequence = uuid.uuid4().hex
    stdout_path = workdir / ".lodge" / f"stdout-{sequence}.txt"
    stderr_path = workdir / ".lodge" / f"stderr-{sequence}.txt"
    results_dir = workdir / ".lodge" / "results" / sequence
    args = [
        sys.executable,
        str(runner_dir / "shell_runner.py"),
        "--stdout-file",
        str(stdout_path),
        "--stderr-file",
        str(stderr_path),
        "--memory-mb",
        str(MEMORY_MB),
        "--cpu-seconds",
        str(CPU_SECONDS),
        "--file-mb",
        str(FILE_MB),
    ]
    if package_path is not None:
        args.extend(["--package-dir", str(package_path)])
    args.append(command)
    env = {
        "PATH": f"{runner_dir / 'bin'}:/usr/local/bin:/usr/bin:/bin",
        "HOME": str(workdir),
        "TMPDIR": str(workdir / ".tmp"),
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "PYTHONPATH": str(runner_dir / "python"),
        "PYTHONDONTWRITEBYTECODE": "1",
        "LODGE_CAPABILITY_SOCKET": str(socket_path),
        "LODGE_RESULTS_DIR": str(results_dir),
    }
    (workdir / ".tmp").mkdir(exist_ok=True)
    sandbox_cancel = DeadlineCancellation(deadline, cancel_event) if deadline else cancel_event
    try:
        completed = os_launch.run_sandboxed_subprocess(
            args,
            writable_root=workdir.parent,
            workdir=workdir,
            env=env,
            timeout=timeout_seconds + MAX_APPROVAL_WAIT_SECONDS if deadline else timeout_seconds,
            extra_binds=[socket_path],
            tmp_dir=workdir / ".tmp",
            cancel_event=sandbox_cancel,
            require_bwrap=package_path is not None,
        )
    except os_launch.SandboxUnavailableError as exc:
        return {"ok": False, "error": f"sandbox unavailable: {exc}"}
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": f"command exceeded {timeout_seconds}s"}
    except SandboxExecutionCancelled:
        if deadline and deadline.expired() and not (cancel_event and cancel_event.is_set()):
            return {"ok": False, "error": f"command exceeded {timeout_seconds}s"}
        raise
    metadata: dict[str, Any] = {}
    try:
        metadata = json.loads((completed.stdout or "{}").strip() or "{}")
    except json.JSONDecodeError:
        metadata = {}
    returncode = int(metadata.get("returncode", completed.returncode))
    stdout = read_stdout_preview(stdout_path, STDOUT_PREVIEW_CHARS, workdir) or StreamPreview(
        text=""
    )
    stderr = read_stderr_preview(stderr_path, STDERR_PREVIEW_CHARS, workdir) or StreamPreview(
        text=str(completed.stderr or "")[-STDERR_PREVIEW_CHARS:]
    )
    result: dict[str, Any] = {
        "ok": returncode == 0,
        "sdk_version": sdk_version,
        "returncode": returncode,
        "stdout_preview": stdout.text,
        "stderr_preview": stderr.text,
        "stdout_complete_path": str(stdout_path.relative_to(workdir)),
        "stderr_complete_path": str(stderr_path.relative_to(workdir)),
    }
    if stdout.note is not None:
        result.update(stdout_preview_only=True, stdout_preview_note=stdout.note)
    if stderr.note is not None:
        result.update(
            stderr_preview_only=True,
            stderr_preview_from="tail",
            stderr_preview_note=stderr.note,
        )
    result.update(capability_results(results_dir, workdir))
    return result


@dataclass(frozen=True)
class StreamPreview:
    """The model-visible part of one output stream; ``note`` is set when partial."""

    text: str
    note: str | None = None


def _read_window(path: Path, workdir: Path, limit: int, *, tail: bool) -> tuple[str, int, bool]:
    """Decode at most ``limit + 1`` characters from one end of ``path``.

    Returns the text, the file size, and whether that text is the whole file.
    UTF-8 spends at most four bytes per character, so the byte window always
    holds ``limit`` characters plus one to detect a longer stream. Raises
    ``FileNotFoundError`` or :class:`UnsafeSandboxPath`.
    """

    fd = open_regular_file(workdir, path.relative_to(workdir))
    if fd is None:
        raise FileNotFoundError(path)
    window = (limit + 1) * 4
    with os.fdopen(fd, "rb") as handle:
        size = os.fstat(handle.fileno()).st_size
        if tail:
            handle.seek(max(size - window, 0))
        raw = handle.read(window)
    text = raw.decode("utf-8", errors="replace")
    return text, size, size <= len(raw) and len(text) <= limit


def _unsafe_stream(stream: str, path: Path, workdir: Path) -> StreamPreview:
    return StreamPreview(
        text="",
        note=(
            f"{stream} was not read: the command replaced {path.relative_to(workdir)} "
            "with a link or a special file."
        ),
    )


def read_stdout_preview(path: Path, limit: int, workdir: Path) -> StreamPreview | None:
    """Preview stdout's head, where results print in order, without loading it all.

    The cut lands on a line boundary when one is close, and a partial preview
    names the complete file and the command that continues it. ``None`` when
    the file does not exist.
    """

    try:
        text, size, whole = _read_window(path, workdir, limit, tail=False)
    except FileNotFoundError:
        return None
    except UnsafeSandboxPath:
        return _unsafe_stream("stdout", path, workdir)
    if whole:
        return StreamPreview(text=text)
    relative = str(path.relative_to(workdir))
    cut = text[:limit]
    boundary = cut.rfind("\n")
    if boundary >= limit * _MIN_BOUNDARY_SHARE:
        cut = cut[: boundary + 1]
        next_line = cut.count("\n") + 1
        rest = f"`tail -n +{next_line} {relative}` continues at line {next_line:,}"
    else:
        rest = f"`tail -c +{len(cut.encode('utf-8')) + 1} {relative}` continues mid-line"
    return StreamPreview(
        text=cut,
        note=(
            f"stdout is {size:,} bytes; this preview is its first {len(cut):,} characters. "
            f"Complete output: {relative}; {rest}."
        ),
    )


def read_stderr_preview(path: Path, limit: int, workdir: Path) -> StreamPreview | None:
    """Preview stderr's tail, where the exception is, without loading it all.

    The preview starts at a line boundary when one is close and names the
    complete file when partial. ``None`` when the file does not exist.
    """

    try:
        text, size, whole = _read_window(path, workdir, limit, tail=True)
    except FileNotFoundError:
        return None
    except UnsafeSandboxPath:
        return _unsafe_stream("stderr", path, workdir)
    if whole:
        return StreamPreview(text=text)
    cut = text[-limit:]
    boundary = cut.find("\n")
    if 0 <= boundary <= limit * (1 - _MIN_BOUNDARY_SHARE):
        cut = cut[boundary + 1 :]
    return StreamPreview(
        text=cut,
        note=(
            f"stderr is {size:,} bytes; this preview is its last {len(cut):,} "
            f"characters. Complete output: {path.relative_to(workdir)}."
        ),
    )


def capability_results(results_dir: Path, workdir: Path) -> dict[str, Any]:
    """List the SDK result files one command wrote, from the SDK's own index.

    The sandbox wrote the index, so it is read without following links and
    only up to ``MAX_INDEX_READ_BYTES``; only a bare filename naming a regular
    file in this command's directory is trusted as a path.
    """

    index = results_dir / "index.jsonl"
    try:
        fd = open_regular_file(workdir, index.relative_to(workdir))
    except UnsafeSandboxPath:
        return {"capability_results_error": f"{index.relative_to(workdir)} is not a plain file"}
    if fd is None:
        return {}
    with os.fdopen(fd, "rb") as handle:
        raw = handle.read(MAX_INDEX_READ_BYTES + 1)
    complete = len(raw) <= MAX_INDEX_READ_BYTES
    lines = raw[:MAX_INDEX_READ_BYTES].decode("utf-8", errors="replace").splitlines()
    if not complete:
        lines = lines[:-1]  # the last line may be cut mid-entry
    entries: list[dict[str, Any]] = []
    total = 0
    for line in lines:
        try:
            entry = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(entry, dict) or not isinstance(entry.get("file"), str):
            continue
        file_name = Path(entry["file"]).name
        if file_name != entry["file"]:
            continue
        size = regular_file_size(workdir, (results_dir / file_name).relative_to(workdir))
        if size is None:
            continue
        total += 1
        if len(entries) < MAX_LISTED_CAPABILITY_RESULTS:
            entries.append(
                {
                    "capability": str(entry.get("capability") or "")[:_CAPABILITY_NAME_CHARS],
                    "path": str((results_dir / file_name).relative_to(workdir)),
                    "bytes": size,
                }
            )
    if not total:
        return {}
    listed: dict[str, Any] = {"capability_results": entries}
    if total > len(entries) or not complete:
        listed["capability_results_index"] = str(index.relative_to(workdir))
        if complete:
            listed["capability_results_total"] = total
        else:
            listed["capability_results_more"] = (
                f"More results than the first {MAX_INDEX_READ_BYTES:,} bytes of the index "
                "list; read the index for all of them."
            )
    return listed


__all__ = [
    "StreamPreview",
    "capability_results",
    "execute_command",
    "read_stderr_preview",
    "read_stdout_preview",
    "shell_workdir",
]
