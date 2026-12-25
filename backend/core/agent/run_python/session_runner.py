"""Sandbox child process for the agent ``run_python`` session tool.

Runs one snippet of agent-authored Python inside a per-conversation working
directory. Mirrors the governed function runner's posture (resource
limits, import allowlist, blocked builtins, structured tracebacks) with one
deliberate difference: ``open`` is allowed but jailed to the session working
directory, because the whole point of the session is file-based artifact work.

This module is copied next to the session directory and executed with
``sys.executable`` — it must stay standalone (stdlib only, no backend imports).
"""

from __future__ import annotations

import argparse
import builtins
import io
import json
import linecache
import mimetypes
import os
import site
import sys
import sysconfig
from typing import Any

_USER_SOURCE_NAME = "<run_python>"
# Approved libraries lazily read these system data files at first use
# (mimetypes db for openpyxl/pandas Excel writes, tz data for dateutil).
# They are read-only reference data, not user files; allow reads so the
# jail does not break legitimate library calls.
_SYSTEM_READONLY_FILES = frozenset(mimetypes.knownfiles)
_SYSTEM_READONLY_PREFIXES = (
    "/usr/share/zoneinfo/",
    "/var/db/timezone/",  # macOS resolves /usr/share/zoneinfo here
)
_MAX_LINE_CHARS = 256
_MAX_FRAMES = 32
_MAX_TRACEBACK_WALK = 2048
_BLOCKED_BUILTINS = frozenset(
    {
        "breakpoint",
        "compile",
        "eval",
        "exec",
        "globals",
        "input",
        "locals",
    }
)


def _set_resource_limits(memory_mb: int, cpu_seconds: int, file_mb: int) -> None:
    try:
        import resource
    except ImportError:  # pragma: no cover - non-posix
        return

    def _try(name: str, soft: int, hard: int) -> None:
        try:
            limit = getattr(resource, name, None)
            if limit is not None:
                resource.setrlimit(limit, (soft, hard))
        except (ValueError, OSError) as exc:
            print(f"[run-python] {name} not applied: {exc}", file=sys.stderr)

    _try("RLIMIT_AS", memory_mb * 1024 * 1024, memory_mb * 1024 * 1024)
    _try("RLIMIT_CPU", cpu_seconds, cpu_seconds + 5)
    _try("RLIMIT_FSIZE", file_mb * 1024 * 1024, file_mb * 1024 * 1024)
    _try("RLIMIT_NPROC", 128, 128)


def _user_frames(exc: BaseException) -> list[dict[str, Any]]:
    frames: list[dict[str, Any]] = []
    tb = exc.__traceback__
    walked = 0
    while tb is not None and walked < _MAX_TRACEBACK_WALK:
        code = tb.tb_frame.f_code
        if code.co_filename == _USER_SOURCE_NAME:
            frames.append(
                {
                    "lineno": tb.tb_lineno,
                    "func": code.co_name,
                    "line": linecache.getline(_USER_SOURCE_NAME, tb.tb_lineno).strip()[
                        :_MAX_LINE_CHARS
                    ],
                }
            )
            if len(frames) >= _MAX_FRAMES:
                break
        tb = tb.tb_next
        walked += 1
    return frames


class _CappedWriter(io.StringIO):
    """StringIO that stops storing past a cap but keeps accepting writes."""

    def __init__(self, cap: int) -> None:
        super().__init__()
        self._cap = cap
        self.truncated = False

    def write(self, text: str) -> int:  # type: ignore[override]
        if self.tell() < self._cap:
            remaining = self._cap - self.tell()
            if len(text) > remaining:
                self.truncated = True
                return super().write(text[:remaining])
            return super().write(text)
        self.truncated = True
        return len(text)


def _site_package_prefixes() -> tuple[str, ...]:
    """Read-only prefixes for the running interpreter's package directories.

    Approved libraries read bundled data files from site-packages at runtime
    (python-docx's bare ``Document()`` loads its packaged default.docx and
    masks the jail's PermissionError as PackageNotFoundError). Reads must be
    allowed; writes stay blocked by the mode check in
    :func:`_is_system_data_read`.
    """
    candidates: list[str] = []
    getsitepackages = getattr(site, "getsitepackages", None)
    if getsitepackages is not None:
        candidates.extend(getsitepackages())
    getusersitepackages = getattr(site, "getusersitepackages", None)
    if getusersitepackages is not None:
        candidates.append(getusersitepackages())
    paths = sysconfig.get_paths()
    candidates.extend(paths.get(name) or "" for name in ("purelib", "platlib"))
    # Layered environments (uv run --with-requirements) add overlay
    # site-packages dirs to sys.path that site.getsitepackages() cannot see
    # because they live outside sys.prefix.
    candidates.extend(
        entry
        for entry in sys.path
        if os.path.basename(entry.rstrip(os.sep)) in ("site-packages", "dist-packages")
    )
    prefixes: list[str] = []
    for candidate in candidates:
        if not candidate:
            continue
        prefix = os.path.realpath(candidate) + os.sep
        if prefix not in prefixes:
            prefixes.append(prefix)
    return tuple(prefixes)


def _is_system_data_read(resolved: str, mode: str, readonly_prefixes: tuple[str, ...]) -> bool:
    if set(mode) - {"r", "b", "t"}:
        return False
    if resolved in _SYSTEM_READONLY_FILES:
        return True
    return resolved.startswith(readonly_prefixes)


def _make_jailed_open(workdir: str, readonly_prefixes: tuple[str, ...]):
    real_open = builtins.open

    def jailed_open(file: Any, mode: str = "r", *args: Any, **kwargs: Any):
        if isinstance(file, int):
            raise PermissionError("opening raw file descriptors is not allowed here")
        raw = os.fspath(file)
        resolved = os.path.realpath(raw if os.path.isabs(raw) else os.path.join(os.getcwd(), raw))
        if resolved != workdir and not resolved.startswith(workdir + os.sep):
            if _is_system_data_read(resolved, str(mode), readonly_prefixes):
                return real_open(resolved, mode, *args, **kwargs)
            raise PermissionError(
                f"path is outside the session working directory: {raw!r}. "
                "Read inputs from inputs/ and write results under the working directory."
            )
        return real_open(resolved, mode, *args, **kwargs)

    return jailed_open


def _make_guarded_import(allowed_roots: frozenset[str]):
    real_import = builtins.__import__

    def guarded_import(
        name: str,
        globals_: Any = None,
        locals_: Any = None,
        fromlist: Any = (),
        level: int = 0,
    ):
        if level != 0:
            raise ImportError("relative imports are not available in run_python")
        root = name.split(".", 1)[0]
        if root not in allowed_roots:
            raise ImportError(
                f"import of {root!r} is not allowed in run_python. "
                f"Available roots include: {', '.join(sorted(allowed_roots))}"
            )
        return real_import(name, globals_, locals_, fromlist, level)

    return guarded_import


def _restricted_builtins(
    workdir: str,
    allowed_roots: frozenset[str],
    readonly_prefixes: tuple[str, ...],
) -> dict[str, Any]:
    table = {
        name: getattr(builtins, name)
        for name in dir(builtins)
        if not name.startswith("_") and name not in _BLOCKED_BUILTINS
    }

    def _blocked(name: str):
        def _raise(*_args: Any, **_kwargs: Any) -> Any:
            raise RuntimeError(f"{name} is not allowed in run_python")

        return _raise

    for name in _BLOCKED_BUILTINS:
        table[name] = _blocked(name)
    jailed = _make_jailed_open(workdir, readonly_prefixes)
    table["open"] = jailed
    table["__import__"] = _make_guarded_import(allowed_roots)
    # dir(builtins) skips dunder names; ``class`` statements need this one.
    table["__build_class__"] = builtins.__build_class__
    # python-docx/openpyxl style snippets often go through io.open / Path.open,
    # which resolve to the io module's open. Patch both layers.
    io.open = jailed  # type: ignore[assignment]
    builtins.open = jailed  # type: ignore[assignment]
    return table


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--workdir", required=True)
    parser.add_argument("--code-file", required=True)
    parser.add_argument("--result-file", required=True)
    parser.add_argument("--allowed-roots-file", required=True)
    parser.add_argument("--memory-mb", type=int, default=1024)
    parser.add_argument("--cpu-seconds", type=int, default=60)
    parser.add_argument("--file-mb", type=int, default=64)
    parser.add_argument("--stdout-cap", type=int, default=20_000)
    parser.add_argument("--package-dir")
    args = parser.parse_args()

    workdir = os.path.realpath(args.workdir)
    # Keep an unjailed handle for runner bookkeeping: the result file lives
    # outside the session jail and must stay writable after open is patched.
    real_open = builtins.open
    with real_open(args.code_file, encoding="utf-8") as handle:
        code = handle.read()
    with real_open(args.allowed_roots_file, encoding="utf-8") as handle:
        allowed_roots = frozenset(json.load(handle))
    result_path = args.result_file

    _set_resource_limits(args.memory_mb, args.cpu_seconds, args.file_mb)
    os.chdir(workdir)
    if args.package_dir:
        sys.path.insert(0, args.package_dir)

    # Populate the lazy mimetypes cache before open() is jailed so libraries
    # that trigger it (openpyxl via pandas.to_excel) reuse the warm cache.
    mimetypes.init()
    # Derive site-packages prefixes before open() is jailed: approved
    # libraries read their bundled data files (python-docx default.docx)
    # from these directories at runtime.
    readonly_prefixes = _SYSTEM_READONLY_PREFIXES + _site_package_prefixes()

    # Make tracebacks able to show user source lines.
    linecache.cache[_USER_SOURCE_NAME] = (
        len(code),
        None,
        code.splitlines(keepends=True),
        _USER_SOURCE_NAME,
    )

    stdout = _CappedWriter(args.stdout_cap)
    stderr = _CappedWriter(args.stdout_cap)
    namespace: dict[str, Any] = {
        "__builtins__": _restricted_builtins(workdir, allowed_roots, readonly_prefixes),
        "__name__": "__main__",
    }
    result: dict[str, Any] = {"ok": False, "stdout": "", "stderr": "", "error": None}
    real_stdout, real_stderr = sys.stdout, sys.stderr
    try:
        sys.stdout, sys.stderr = stdout, stderr
        compiled = compile(code, _USER_SOURCE_NAME, "exec")
        exec(compiled, namespace)  # nosec B102 # noqa: S102 - jailed sandbox entrypoint
        result["ok"] = True
    except BaseException as exc:  # noqa: BLE001 - report everything to the agent
        result["error"] = {
            "type": type(exc).__name__,
            "message": str(exc)[:2_000],
            "frames": _user_frames(exc),
        }
    finally:
        sys.stdout, sys.stderr = real_stdout, real_stderr
        result["stdout"] = stdout.getvalue()
        result["stderr"] = stderr.getvalue()
        result["stdout_truncated"] = stdout.truncated
        with real_open(result_path, "w", encoding="utf-8") as handle:
            json.dump(result, handle)
    return 0


if __name__ == "__main__":
    sys.exit(main())
