"""Per-conversation sandboxed Python sessions for the ``run_python`` tool.

Each conversation gets a persistent working directory where input assets are
staged as real files and agent code runs in a resource-limited, network-isolated
subprocess (see :mod:`backend.core.agent.run_python.session_runner`). Files persist
across calls so the agent can iterate: run, read the traceback, fix, re-run,
then deliver finished artifacts through governed materialization.

Import policy reuses the vetted workflow-function package allowlist plus a few
extra stdlib modules needed for file work. ``open`` is allowed but jailed to the
session directory by the runner.
"""

from __future__ import annotations

import ast
import json
import logging
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Any, Callable

import backend.core.agent.run_python.session_runner as _runner_module
import backend.core.agent.run_python.session_storage as _session_storage
import backend.core.sandbox.os_launch as os_launch
from backend.core.agent.workflow_automation.function_source_policy import (
    PACKAGE_IMPORT_ROOTS,
    SAFE_STDLIB_IMPORT_ROOTS,
)
from backend.core.sandbox.egress_broker import SOCKET_ENV as EGRESS_SOCKET_ENV
from backend.core.sandbox.lodge_net_client import stage_lodge_net

logger = logging.getLogger(__name__)
SESSION_ROOT_ENV = _session_storage.SESSION_ROOT_ENV
session_root = _session_storage.session_root
session_workdir = _session_storage.session_workdir

MAX_CODE_CHARS = 200_000
# Limits are sized so a single session can assemble large deliverables
# (multi-hundred-page documents, tens of MB) across incremental calls:
# delivery accepts the finished artifact, the file cap leaves room for the
# working document plus staged CSV exports, and memory covers large pandas
# frames alongside docx assembly. Wall clock bounds one long pass (for
# example rendering a huge docx); CPU is set proportionally below it.
MAX_DELIVER_BYTES = 100 * 1024 * 1024
WALL_CLOCK_SECONDS = 300
MEMORY_MB = 2048
CPU_SECONDS = 240
FILE_MB = 256
STDOUT_CAP_CHARS = 20_000
MAX_LISTED_FILES = 200

_EXTRA_STDLIB_ROOTS = frozenset(
    {"copy", "glob", "inspect", "mimetypes", "struct", "unicodedata", "zipfile"}
)
# Reserved root for skill helper packages staged into the session by
# load_skill (see backend.core.agent.skills.staging.SKILLS_IMPORT_ROOT).
# The staged code is first-party, vetted, and depends only on already
# allowed roots; it lives in the writable session dir like agent code.
_SKILLS_IMPORT_ROOT = frozenset({"lodge_skills"})
# Sandbox-side half of brokered network egress. Staged into every session
# (see lodge_net_client.stage_lodge_net); inert without the broker socket,
# so a session with no broker gets a fetch that explains the absence
# rather than an ImportError.
_NET_IMPORT_ROOT = frozenset({"lodge_net"})
ALLOWED_IMPORT_ROOTS: frozenset[str] = (
    frozenset(SAFE_STDLIB_IMPORT_ROOTS)
    | _EXTRA_STDLIB_ROOTS
    | _SKILLS_IMPORT_ROOT
    | _NET_IMPORT_ROOT
    | frozenset(root for roots in PACKAGE_IMPORT_ROOTS.values() for root in roots)
)
_BLOCKED_CALL_NAMES = frozenset(
    {"breakpoint", "compile", "eval", "exec", "globals", "input", "locals", "__import__"}
)
_RUNNER_SOURCE = Path(_runner_module.__file__).resolve()


@dataclass(frozen=True)
class SessionRunResult:
    ok: bool
    stdout: str
    stderr: str
    stdout_truncated: bool
    error: dict[str, Any] | None
    files_created: list[dict[str, Any]]
    files_changed: list[dict[str, Any]]


def _runner_dir(workdir: Path) -> Path:
    runner_dir = workdir.parent / "runner"
    if runner_dir.is_symlink():
        raise ValueError("invalid session runner directory")
    runner_dir.mkdir(parents=True, exist_ok=True)
    return runner_dir


def validate_session_code(code: str, *, package_roots: frozenset[str] = frozenset()) -> None:
    """Static checks before spending a subprocess: syntax, imports, builtins."""
    if not code.strip():
        raise ValueError("code is required")
    if len(code) > MAX_CODE_CHARS:
        raise ValueError(f"code exceeds the {MAX_CODE_CHARS // 1000}k character limit")
    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        raise ValueError(f"python syntax error at line {exc.lineno}: {exc.msg}") from exc
    allowed_roots = ALLOWED_IMPORT_ROOTS | (package_roots - sys.stdlib_module_names)
    blocked_imports = sorted({root for root in _imported_roots(tree) if root not in allowed_roots})
    if blocked_imports:
        raise ValueError(
            "imports not allowed in run_python: "
            + ", ".join(blocked_imports)
            + ". Allowed roots: "
            + ", ".join(sorted(allowed_roots))
        )
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id in _BLOCKED_CALL_NAMES
        ):
            raise ValueError(f"{node.func.id}() is not allowed in run_python")


def _imported_roots(tree: ast.Module) -> set[str]:
    roots: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                roots.add(alias.name.split(".", 1)[0])
        elif isinstance(node, ast.ImportFrom):
            if node.level != 0 or node.module is None:
                roots.add("<relative>")
            else:
                roots.add(node.module.split(".", 1)[0])
    return roots


def run_session_code(
    workdir: Path,
    code: str,
    *,
    broker: Any | None = None,
    package_path: Path | None = None,
    package_roots: frozenset[str] = frozenset(),
) -> SessionRunResult:
    """Execute validated code in the sandbox subprocess; report file changes.

    ``broker`` is a running :class:`~backend.core.sandbox.egress_broker.
    EgressBroker`. Its socket is bind-mounted into the jail at its own
    short path (session roots blow the AF_UNIX limit), so the address the
    sandbox is handed is the address it can reach. Omitted, the session
    has no network at all, which stays the default for every caller that
    does not opt in.
    """
    runner_dir = _runner_dir(workdir)
    stage_lodge_net(runner_dir)
    runner_path = _ensure_runner_copy(runner_dir)
    code_path = runner_dir / "code.py"
    _write_bytes_nofollow(code_path, code.encode("utf-8"))
    roots_path = _ensure_allowed_roots_file(
        runner_dir, ALLOWED_IMPORT_ROOTS | (package_roots - sys.stdlib_module_names)
    )
    result_path = runner_dir / "result.json"
    result_path.unlink(missing_ok=True)

    before = _snapshot(workdir)
    args = [
        sys.executable,
        str(runner_path),
        "--workdir",
        str(workdir),
        "--code-file",
        str(code_path),
        "--result-file",
        str(result_path),
        "--allowed-roots-file",
        str(roots_path),
        "--memory-mb",
        str(MEMORY_MB),
        "--cpu-seconds",
        str(CPU_SECONDS),
        "--file-mb",
        str(FILE_MB),
        "--stdout-cap",
        str(STDOUT_CAP_CHARS),
    ]
    if package_path is not None:
        args.extend(["--package-dir", str(package_path)])
    # Scratch tempdir lives inside the jail: libraries that use tempfile
    # (openpyxl worksheet writers, PIL) work without opening /tmp, and the
    # dot-name keeps transient files out of snapshots and list_files.
    tmp_dir = workdir / ".tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    env = {
        "PATH": _safe_path_env(),
        "HOME": str(runner_dir),
        "TMPDIR": str(tmp_dir),
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONIOENCODING": "utf-8",
    }
    if broker is not None:
        # The only address the sandbox can reach. Passed by path because
        # the socket sits in the writable root, which is bind-mounted at
        # the same path inside the jail.
        env[EGRESS_SOCKET_ENV] = str(broker.socket_path)
    # Wrap the runner in the strongest available OS sandbox. The whole
    # session container (workdir.parent, holding work/ and runner/) is the
    # only writable path inside the jail. A host with no working sandbox
    # fails closed here rather than running agent code unconfined.
    completed: subprocess.CompletedProcess[str] | subprocess.TimeoutExpired
    try:
        completed = os_launch.run_sandboxed_subprocess(
            args,
            writable_root=workdir.parent,
            workdir=workdir,
            env=env,
            timeout=WALL_CLOCK_SECONDS,
            extra_binds=[broker.socket_path] if broker is not None else None,
            tmp_dir=tmp_dir,
            require_bwrap=package_path is not None,
        )
    except os_launch.SandboxUnavailableError as exc:
        logger.error("run_python refused: %s", exc)
        return SessionRunResult(
            ok=False,
            stdout="",
            stderr="",
            stdout_truncated=False,
            error={"type": "SandboxUnavailable", "message": str(exc), "frames": []},
            files_created=[],
            files_changed=[],
        )
    except subprocess.TimeoutExpired as exc:
        completed = exc

    if isinstance(completed, subprocess.TimeoutExpired):
        error: dict[str, Any] | None = {
            "type": "Timeout",
            "message": f"execution exceeded {WALL_CLOCK_SECONDS}s wall-clock limit",
            "frames": [],
        }
        payload: dict[str, Any] = {"ok": False, "stdout": "", "stderr": "", "error": error}
    else:
        payload = _load_result(result_path, completed)
    after = _snapshot(workdir)
    created, changed = _diff_snapshots(before, after)
    return SessionRunResult(
        ok=bool(payload.get("ok")),
        stdout=str(payload.get("stdout") or ""),
        stderr=str(payload.get("stderr") or ""),
        stdout_truncated=bool(payload.get("stdout_truncated")),
        error=payload.get("error"),
        files_created=created,
        files_changed=changed,
    )


def _read_text_nofollow(path: Path) -> str:
    import os

    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags)
    with os.fdopen(fd, "r", encoding="utf-8") as handle:
        return handle.read()


def _write_bytes_nofollow(path: Path, data: bytes) -> None:
    import os

    if path.is_symlink():
        path.unlink()
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags, 0o600)
    with os.fdopen(fd, "wb") as handle:
        handle.write(data)


def _ensure_runner_copy(runner_dir: Path) -> Path:
    """Copy the sandbox runner into the session only when absent or stale.

    The runner source is static per process, so re-copying it on every run
    is wasted IO; a session directory that outlives a deploy still picks up
    the new runner because the source file's mtime moves past the copy's.
    """
    runner_path = runner_dir / "python_session_runner.py"
    if runner_path.is_symlink():
        runner_path.unlink()
    try:
        source_stat = _RUNNER_SOURCE.stat()
        target_stat = runner_path.lstat()
        if (
            target_stat.st_size == source_stat.st_size
            and target_stat.st_mtime_ns >= source_stat.st_mtime_ns
        ):
            return runner_path
    except OSError:
        pass
    _write_bytes_nofollow(runner_path, _RUNNER_SOURCE.read_bytes())
    return runner_path


def _ensure_allowed_roots_file(
    runner_dir: Path, allowed_roots: frozenset[str] = ALLOWED_IMPORT_ROOTS
) -> Path:
    """Write allowed_roots.json only when its content would change.

    The allowlist is frozen at import time, so per-run rewrites only matter
    for sessions created under a different allowlist (deploys); a content
    compare keeps those correct without churning the file every call.
    """
    roots_path = runner_dir / "allowed_roots.json"
    payload = json.dumps(sorted(allowed_roots))
    try:
        if _read_text_nofollow(roots_path) == payload:
            return roots_path
    except OSError:
        pass
    _write_bytes_nofollow(roots_path, payload.encode("utf-8"))
    return roots_path


def _safe_path_env() -> str:
    import os

    return os.environ.get("PATH", "/usr/bin:/bin")


def _load_result(
    result_path: Path,
    completed: subprocess.CompletedProcess[str],
) -> dict[str, Any]:
    try:
        return json.loads(_read_text_nofollow(result_path))
    except (OSError, json.JSONDecodeError):
        stderr = (completed.stderr or "")[:2_000]
        return {
            "ok": False,
            "stdout": (completed.stdout or "")[:STDOUT_CAP_CHARS],
            "stderr": stderr,
            "error": {
                "type": "SandboxFailure",
                "message": (
                    "the python process exited without a result" + (f": {stderr}" if stderr else "")
                ),
                "frames": [],
            },
        }


def _snapshot(workdir: Path) -> dict[str, tuple[int, int]]:
    snapshot: dict[str, tuple[int, int]] = {}
    for path in workdir.rglob("*"):
        if path.is_symlink() or not path.is_file():
            continue
        try:
            stat = path.lstat()
        except OSError:
            continue
        snapshot[str(path.relative_to(workdir))] = (stat.st_size, stat.st_mtime_ns)
    return snapshot


def _diff_snapshots(
    before: dict[str, tuple[int, int]],
    after: dict[str, tuple[int, int]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    created = [
        {"path": rel, "size_bytes": size}
        for rel, (size, _) in sorted(after.items())
        if rel not in before
    ]
    changed = [
        {"path": rel, "size_bytes": size}
        for rel, (size, mtime) in sorted(after.items())
        if rel in before and before[rel] != (size, mtime)
    ]
    return created[:MAX_LISTED_FILES], changed[:MAX_LISTED_FILES]


def list_session_files(workdir: Path) -> list[dict[str, Any]]:
    files = [
        {"path": rel, "size_bytes": size} for rel, (size, _) in sorted(_snapshot(workdir).items())
    ]
    return files[:MAX_LISTED_FILES]


def resolve_session_file(workdir: Path, relative: str) -> Path:
    """Resolve a session-relative path, refusing escapes from the jail."""
    if not relative or not relative.strip():
        raise ValueError("path is required")
    raw_candidate = workdir / relative
    if raw_candidate.is_symlink():
        raise ValueError(f"symlinks are not allowed in session files: {relative!r}")
    candidate = raw_candidate.resolve()
    workdir_resolved = workdir.resolve()
    if candidate != workdir_resolved and workdir_resolved not in candidate.parents:
        raise ValueError(f"path is outside the session working directory: {relative!r}")
    if not candidate.is_file():
        raise ValueError(f"no such session file: {relative!r}")
    return candidate


def stage_bytes(workdir: Path, filename: str, content: bytes) -> str:
    """Write input bytes into inputs/ with a sanitized, collision-safe name.

    Identical content reuses the existing file; different content under the
    same name gets a numbered suffix so a re-staged asset never silently
    serves stale bytes.
    """
    safe = Path(filename).name.strip() or "input.bin"
    target = workdir / "inputs" / safe
    stem, suffix = target.stem, target.suffix
    counter = 2
    while target.exists() or target.is_symlink():
        if not target.is_symlink() and target.lstat().st_size == len(content):
            with target.open("rb") as existing:
                if all(
                    existing.read(1024 * 1024) == content[start : start + 1024 * 1024]
                    for start in range(0, len(content), 1024 * 1024)
                ) and not existing.read(1):
                    return str(target.relative_to(workdir))
        target = workdir / "inputs" / f"{stem}_{counter}{suffix}"
        counter += 1
    _write_bytes_nofollow(target, content)
    return str(target.relative_to(workdir))


def stage_stream(
    workdir: Path,
    filename: str,
    write_to: Callable[[IO[bytes]], int],
) -> tuple[str, int]:
    """Stream an input into the session with bounded memory and atomic publish."""
    safe = Path(filename).name.strip() or "input.bin"
    inputs_dir = workdir / "inputs"
    inputs_dir.mkdir(parents=True, exist_ok=True)
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w+b",
            dir=inputs_dir,
            prefix=f".{safe}.",
            suffix=".partial",
            delete=False,
        ) as temporary:
            temporary_path = Path(temporary.name)
            reported_size = write_to(temporary)
            temporary.flush()
        actual_size = temporary_path.stat().st_size
        if reported_size != actual_size:
            raise ValueError(
                f"staged input size mismatch for {safe!r}: "
                f"writer reported {reported_size}, wrote {actual_size}"
            )
        target = inputs_dir / safe
        stem, suffix = target.stem, target.suffix
        counter = 2
        while target.exists():
            if _files_equal(target, temporary_path):
                temporary_path.unlink()
                return str(target.relative_to(workdir)), actual_size
            target = inputs_dir / f"{stem}_{counter}{suffix}"
            counter += 1
        temporary_path.replace(target)
        temporary_path = None
        return str(target.relative_to(workdir)), actual_size
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)


def _files_equal(left: Path, right: Path) -> bool:
    if left.stat().st_size != right.stat().st_size:
        return False
    with left.open("rb") as left_handle, right.open("rb") as right_handle:
        while True:
            left_chunk = left_handle.read(1024 * 1024)
            right_chunk = right_handle.read(1024 * 1024)
            if left_chunk != right_chunk:
                return False
            if not left_chunk:
                return True
