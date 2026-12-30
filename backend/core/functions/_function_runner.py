"""Sandbox runner for generated functions."""

from __future__ import annotations

import argparse
import builtins
import errno
import importlib
import inspect
import json
import linecache
import os
import sys
from collections.abc import Callable
from typing import Any, cast

_USER_SOURCE_NAME = "<function>"
_MAX_LINE_CHARS = 256
_MAX_FRAMES = 32
_MAX_TRACEBACK_WALK = 2048
_BLOCKED_IMPORT_MESSAGE = "import is not allowed in this function"
# Kept in step with ``BLOCKED_BUILTINS`` in
# ``backend.core.agent.workflow_automation.function_source_io_catalog``: the
# static policy refuses these before a run and this removes them at run time.
# ``dir``, ``setattr`` and ``delattr`` stay available; the static policy refuses
# them only with computed or internal attribute names.
_BLOCKED_BUILTINS = frozenset(
    {
        "breakpoint",
        "compile",
        "eval",
        "exec",
        "globals",
        "input",
        "locals",
        "open",
    }
)


def _set_resource_limits(
    memory_mb: int,
    cpu_seconds: int,
    file_mb: int,
    proc_cap: int,
) -> None:
    try:
        import resource
    except ImportError:  # pragma: no cover
        return

    def _try(name: str, soft: int, hard: int) -> None:
        try:
            limit = getattr(resource, name, None)
            if limit is not None:
                resource.setrlimit(limit, (soft, hard))
        except (ValueError, OSError) as exc:
            print(f"[operation-runner] {name} not applied: {exc}", file=sys.stderr)

    _try("RLIMIT_AS", memory_mb * 1024 * 1024, memory_mb * 1024 * 1024)
    _try("RLIMIT_CPU", cpu_seconds, cpu_seconds + 5)
    _try("RLIMIT_FSIZE", file_mb * 1024 * 1024, file_mb * 1024 * 1024)
    _try("RLIMIT_NPROC", max(proc_cap, 128), max(proc_cap, 128))


def _user_frames(exc: BaseException) -> list[dict[str, object]]:
    frames: list[dict[str, object]] = []
    tb = exc.__traceback__
    walked = 0
    while tb is not None and walked < _MAX_TRACEBACK_WALK:
        co = tb.tb_frame.f_code
        if co.co_filename == _USER_SOURCE_NAME:
            frames.append(
                {
                    "lineno": tb.tb_lineno,
                    "func": co.co_name,
                    "line": linecache.getline(
                        _USER_SOURCE_NAME,
                        tb.tb_lineno,
                    ).strip()[:_MAX_LINE_CHARS],
                }
            )
            if len(frames) >= _MAX_FRAMES:
                break
        tb = tb.tb_next
        walked += 1
    return frames


def _write_error(
    error_path: str | None,
    exc: BaseException | None = None,
    *,
    failure_stage: str | None = None,
) -> None:
    if not error_path:
        return
    payload = {
        "exception_type": type(exc).__name__ if exc is not None else "Error",
        "frames": _user_frames(exc) if exc is not None else [],
        "failure_stage": failure_stage,
        "error_code": (
            errno.errorcode.get(exc.errno)
            if isinstance(exc, OSError) and exc.errno is not None
            else None
        ),
    }
    try:
        fd = os.open(error_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "w") as handle:
            json.dump(payload, handle)
    except OSError as exc:
        print(f"[operation-runner] failed to write error file: {exc}", file=sys.stderr)


def _run_user_code(source_code: str, namespace: dict[str, object]) -> None:
    runner = getattr(__builtins__, "exec", None)
    if runner is None:
        runner = __builtins__["exec"]  # type: ignore[index]
    runner(compile(source_code, _USER_SOURCE_NAME, "exec"), namespace)


def _safe_builtins(allowed_import_roots: set[str]) -> dict[str, object]:
    safe = dict(vars(builtins))
    for name in _BLOCKED_BUILTINS:
        safe.pop(name, None)
    real_import = builtins.__import__

    def guarded_import(
        name: str,
        globals=None,  # noqa: A002 - matches __import__ signature
        locals=None,  # noqa: A002 - matches __import__ signature
        fromlist=(),
        level: int = 0,
    ):
        if level != 0:
            raise ImportError(_BLOCKED_IMPORT_MESSAGE)
        root = name.split(".", 1)[0]
        if root not in allowed_import_roots:
            raise ImportError(_BLOCKED_IMPORT_MESSAGE)
        return real_import(name, globals, locals, fromlist, level)

    safe["__import__"] = guarded_import
    safe.update(_guarded_attribute_builtins())
    return safe


class InternalAttributeRefused(PermissionError):
    """Function code named an internal (underscore) attribute dynamically."""


def _public_attribute_name(name: object) -> str:
    """Return ``name`` as an exact ``str``, refusing names that start with ``_``.

    ``str.__getitem__`` with a full slice copies a ``str`` subclass into a plain
    ``str``, so an overridden ``startswith`` or ``__eq__`` cannot change what
    the real lookup receives.
    """
    if not isinstance(name, str):
        raise TypeError(f"attribute name must be a string, not {type(name).__name__}")
    plain = str.__getitem__(name, slice(None))
    if str.startswith(plain, "_"):
        raise InternalAttributeRefused(
            f"function code cannot look up the attribute {plain!r} by name: names "
            "starting with '_' are internal. Use a public attribute name."
        )
    return plain


def _guarded_attribute_builtins() -> dict[str, Callable[..., Any]]:
    """``getattr``/``hasattr``/``setattr``/``delattr`` that refuse internal names.

    The static policy refuses literal internal names before a run; these close
    computed ones (``'__%s__' % 'self'``, ``''.join(...)``, values from inputs).
    Each wrapper reaches the real builtin only through the ``builtins`` module,
    which function code can reach only through dunder attributes the static
    policy refuses and these wrappers refuse by name.
    """

    def getattr(obj: object, name: object, *default: object) -> object:  # noqa: A001
        return builtins.getattr(obj, _public_attribute_name(name), *default)

    def hasattr(obj: object, name: object) -> bool:  # noqa: A001
        return builtins.hasattr(obj, _public_attribute_name(name))

    def setattr(obj: object, name: object, value: object) -> None:  # noqa: A001
        builtins.setattr(obj, _public_attribute_name(name), value)

    def delattr(obj: object, name: object) -> None:  # noqa: A001
        builtins.delattr(obj, _public_attribute_name(name))

    return {"getattr": getattr, "hasattr": hasattr, "setattr": setattr, "delattr": delattr}


def _make_open_input() -> Callable[..., Any]:
    """Return ``open_input(staged_path, mode='rb')`` confined to ``inputs/``.

    Staged inputs are written under ``<cwd>/inputs/`` by the runtime. This is the
    only filesystem handle exposed to user code (``open`` is blocked) and it
    refuses anything that escapes the staged directory, so an operation can stream
    a large input (e.g. ``gzip.GzipFile(fileobj=open_input(path))``) without
    being able to read elsewhere.
    """
    inputs_root = os.path.realpath(os.path.join(os.getcwd(), "inputs"))

    def open_input(staged_path: str, mode: str = "rb") -> Any:
        if mode not in ("rb", "r", "rt"):
            raise ValueError("open_input only supports read modes ('rb', 'r', 'rt')")
        if not isinstance(staged_path, str) or not staged_path:
            raise ValueError("open_input requires a staged_path string")
        resolved = os.path.realpath(os.path.join(os.getcwd(), staged_path))
        if resolved != inputs_root and not resolved.startswith(inputs_root + os.sep):
            raise ValueError("open_input path is outside the staged inputs directory")
        return open(resolved, mode)  # noqa: PTH123 - constrained staged-input reader

    return open_input


def _make_emit_output(path: str | None) -> tuple[Callable[..., None], Callable[[], None]]:
    """Return ``(emit_output, close)`` writing one output dict per NDJSON line.

    Each ``emit_output(out)`` serializes one output and appends it to ``path``,
    flushing immediately so a large fan-out never holds all outputs in memory and
    the runtime can materialize them incrementally. If no path is configured the
    emit is a no-op (the function must then return outputs in its manifest).
    """
    if not path:

        def _noop(_output: object) -> None:
            raise RuntimeError(
                "emit_output is unavailable for this run; return outputs in the manifest"
            )

        return _noop, (lambda: None)

    handle = open(path, "w", encoding="utf-8")  # noqa: PTH123 - runtime-provided sink path

    def emit_output(output: object) -> None:
        if not isinstance(output, dict):
            raise TypeError("emit_output requires a dict output")
        handle.write(json.dumps(output))
        handle.write("\n")
        handle.flush()

    def close() -> None:
        try:
            handle.close()
        except OSError:
            pass

    return emit_output, close


def _valid_run_signature(run_fn: object) -> bool:
    try:
        signature = inspect.signature(cast(Callable[..., Any], run_fn))
    except (TypeError, ValueError):
        return False
    params = list(signature.parameters.values())
    if len(params) != 1:
        return False
    param = params[0]
    return (
        param.name == "context"
        and param.kind is inspect.Parameter.POSITIONAL_OR_KEYWORD
        and param.default is inspect.Parameter.empty
    )


def _attach_staged_rows(context: dict[str, Any], staged_rows_path: str) -> None:
    """Give each input whose table was staged on disk its ``rows``."""
    # The runtime copies this module beside the runner only for such a run.
    staged_rows = importlib.import_module("_function_rows").StagedRows
    with open(staged_rows_path, encoding="utf-8") as handle:
        files = json.load(handle)
    root = os.path.dirname(staged_rows_path)
    for index, paths in files.items():
        context["inputs"][int(index)]["rows"] = staged_rows(
            os.path.join(root, paths["rows"]), os.path.join(root, paths["offsets"])
        )


def _main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", required=True)
    parser.add_argument("--context", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--allowed-imports", required=True)
    parser.add_argument("--error", required=False, default=None)
    parser.add_argument("--streamed-outputs", required=False, default=None)
    parser.add_argument("--staged-rows", required=False, default=None)
    parser.add_argument("--package-dir", required=False, default=None)
    parser.add_argument("--memory-mb", type=int, default=512)
    parser.add_argument("--cpu-seconds", type=int, default=30)
    parser.add_argument("--file-mb", type=int, default=32)
    parser.add_argument("--proc-cap", type=int, default=16)
    args = parser.parse_args()

    try:
        with open(args.source, encoding="utf-8") as handle:
            source_code = handle.read()
        linecache.cache[_USER_SOURCE_NAME] = (
            len(source_code),
            None,
            source_code.splitlines(keepends=True),
            _USER_SOURCE_NAME,
        )
        with open(args.context, encoding="utf-8") as handle:
            context = json.load(handle)
        if args.staged_rows:
            _attach_staged_rows(context, args.staged_rows)
        with open(args.allowed_imports, encoding="utf-8") as handle:
            allowed_imports_raw = json.load(handle)
    except OSError as exc:
        print(f"[operation-runner] setup failed: {exc}", file=sys.stderr)
        _write_error(args.error, exc, failure_stage="setup")
        return 5
    except json.JSONDecodeError as exc:
        print(f"[operation-runner] context is invalid JSON: {exc}", file=sys.stderr)
        _write_error(args.error, exc, failure_stage="input_decode")
        return 5
    if not isinstance(allowed_imports_raw, list) or not all(
        isinstance(item, str) for item in allowed_imports_raw
    ):
        print("[operation-runner] allowed imports file is invalid", file=sys.stderr)
        _write_error(args.error, failure_stage="input_validation")
        return 5

    _set_resource_limits(args.memory_mb, args.cpu_seconds, args.file_mb, args.proc_cap)
    if args.package_dir:
        sys.path.insert(0, args.package_dir)

    safe_builtins = _safe_builtins(set(allowed_imports_raw))
    try:
        emit_output, close_emitter = _make_emit_output(args.streamed_outputs)
    except OSError as exc:
        print(f"[operation-runner] output setup failed: {exc}", file=sys.stderr)
        _write_error(args.error, exc, failure_stage="output_setup")
        return 5
    namespace: dict[str, object] = {
        "__name__": "__function__",
        "__builtins__": safe_builtins,
        # Constrained reader for staged file/document inputs. User code can't call
        # ``open`` (blocked), so this is the only way to stream a staged input,
        # and it is confined to the staged ``inputs/`` directory.
        "open_input": _make_open_input(),
        # Streamed output sink: emit one output dict at a time for large fan-outs
        # (e.g. one document per page) so they never accumulate in one in-memory
        # manifest. Outputs emitted here are merged with any returned in run()'s
        # manifest; use this instead of a growing outputs[] list for big runs.
        "emit_output": emit_output,
    }
    try:
        _run_user_code(source_code, namespace)
    except BaseException as exc:  # noqa: BLE001
        print(f"[operation-runner] source raised: {type(exc).__name__}", file=sys.stderr)
        _write_error(args.error, exc)
        return 4

    run_fn = namespace.get("run")
    if not callable(run_fn) or not _valid_run_signature(run_fn):
        print("[operation-runner] source must define `def run(context): ...`", file=sys.stderr)
        _write_error(args.error)
        return 2

    try:
        manifest = run_fn(context)
    except BaseException as exc:  # noqa: BLE001
        print(f"[operation-runner] run() raised: {type(exc).__name__}", file=sys.stderr)
        _write_error(args.error, exc)
        return 4
    finally:
        close_emitter()

    if not isinstance(manifest, dict):
        print("[operation-runner] run() must return a dict manifest", file=sys.stderr)
        _write_error(args.error)
        return 3
    try:
        with open(args.output, "w", encoding="utf-8") as handle:
            json.dump(manifest, handle)
    except (OSError, TypeError, ValueError) as exc:
        print(f"[operation-runner] failed to write manifest: {exc}", file=sys.stderr)
        _write_error(args.error, exc, failure_stage="manifest_write")
        return 5
    return 0


if __name__ == "__main__":
    sys.exit(_main())
