"""Python transform sandbox runner — runs as a child process.

DO NOT IMPORT FROM APPLICATION CODE. This file is invoked via
``python -m backend.core.transforms.runners.python <args>`` from
:mod:`backend.core.transforms.execution.python`. It runs in a
child process with restricted resource limits and ends by
either writing the user's output DataFrame to ``output_path``
or exiting with a non-zero code that the parent maps to a
caller-facing error.

The runner is the security boundary for user-supplied Python
code: every safety knob (RLIMIT_AS, RLIMIT_CPU, RLIMIT_NPROC,
RLIMIT_FSIZE) is set as the FIRST thing this process does,
BEFORE any heavy import. That ordering matters — once pandas
+ pyarrow are imported the process is already 100+ MB; setting
the memory limit after the fact would either crash the runner
itself or fail to bind tightly enough to bound user code.

CLI:
    python -m backend.core.transforms.runners.python \\
        --output PATH \\
        --source PATH \\
        --inputs PATH \\
        --error PATH \\
        [--memory-mb N] [--cpu-seconds N] [--file-mb N] [--proc-cap N]

Exit codes:
    0   success
    2   user code failed to define a valid ``transform(inputs)`` callable
    3   ``transform`` returned non-DataFrame
    4   user code raised an unhandled exception during compile / call
    5   I/O error setting up inputs or writing output
    Other non-zero codes (137, etc) come from the OS killing
    the process for OOM, CPU limit, etc — the parent treats any
    non-zero code as failure.

Structured error file (``--error PATH``):
    On user-attributable failures (exit codes 2, 3, 4) and safe system
    failures (exit code 5), the runner writes a JSON object describing
    the exception class. User failures also include traceback frames whose
    filename is ``<transform>`` — i.e. lines in the user's own source.
    System failures include only an identifier-shaped execution stage and
    errno name. Runtime exception messages are never serialized.

    The exception's ``str(exc)`` is deliberately NOT serialised:
    user code can ``raise ValueError(open('/proc/<api_pid>/environ').read())``
    and the message would otherwise propagate to the HTTP
    response, turning the error path into an in-band exfil channel
    for api-process secrets. See ``_runner_errors.py`` docstring.

    The file is opened ``O_CREAT | O_EXCL | O_NOFOLLOW`` so user
    code that pre-plants the path can't sneak its own payload
    in: the runner's write fails cleanly and the parent never
    surfaces the planted content.
"""

from __future__ import annotations

import argparse
import errno
import inspect
import json
import linecache
import os
import sys
import traceback

# Filename the user-supplied source compiles under. Frames whose
# ``co_filename`` matches this string come from user code; any
# other frame (the runner, a stdlib call, a pandas internal) is
# filtered out before the error file is written.
_USER_SOURCE_NAME = "<transform>"

# Per-frame line text cap.
_MAX_LINE_CHARS = 256
_MAX_FRAMES = 32

# Upper bound on traceback chain traversal. The filter keeps only
# frames whose filename matches ``_USER_SOURCE_NAME``, so a deeply
# nested RecursionError that bottoms out in pandas can carry
# thousands of non-matching frames before we'd hit ``_MAX_FRAMES``
# collected user frames. Cap the walk itself so a runaway
# traceback can't make error reporting itself expensive.
_MAX_TRACEBACK_WALK = 2048


def _set_resource_limits(
    memory_mb: int,
    cpu_seconds: int,
    file_mb: int,
    proc_cap: int,
) -> None:
    """Apply OS-level limits BEFORE any heavy import.

    Errors inside this function are best-effort: macOS dev
    machines don't honor RLIMIT_AS the same way Linux containers
    do, so a ValueError / OSError on macOS is a soft warning.
    Production runs Linux where the limits actually bind.
    """
    try:
        import resource
    except ImportError:  # pragma: no cover — Windows
        return

    def _try(name: str, soft: int, hard: int) -> None:
        try:
            limit = getattr(resource, name, None)
            if limit is None:
                return
            resource.setrlimit(limit, (soft, hard))
        except (ValueError, OSError) as e:
            print(f"[runner] {name} not applied: {e}", file=sys.stderr)

    _try("RLIMIT_AS", memory_mb * 1024 * 1024, memory_mb * 1024 * 1024)
    _try("RLIMIT_CPU", cpu_seconds, cpu_seconds + 5)
    _try("RLIMIT_FSIZE", file_mb * 1024 * 1024, file_mb * 1024 * 1024)
    effective_proc_cap = _effective_proc_cap(proc_cap)
    _try("RLIMIT_NPROC", effective_proc_cap, effective_proc_cap)


def _effective_proc_cap(proc_cap: int) -> int:
    """Return an RLIMIT_NPROC cap that leaves room for this uid's
    existing container threads.

    Linux applies RLIMIT_NPROC to the real uid, not to this child
    process tree. The API process, uvicorn workers, and imported C
    runtimes share the same uid, so setting the hard cap below the
    uid's already-live task count makes even a harmless pandas import
    fail with pthread_create/EAGAIN. Keep the requested per-runner
    headroom while avoiding a cap that is already exhausted.

    Native runtimes loaded by pandas/pyarrow can briefly create
    far more helper threads than the pure-Python transform itself
    asks for. A small exhausted uid-wide cap fails during import
    with pthread_create/EAGAIN before user code runs, so keep a
    production-sized floor while preserving a finite bound.
    """
    try:
        uid = os.getuid()
        tasks = 0
        for entry in os.scandir("/proc"):
            if not entry.name.isdigit():
                continue
            status_path = os.path.join(entry.path, "status")
            try:
                with open(status_path, encoding="utf-8") as f:
                    status = f.read()
            except OSError:
                continue
            uid_line = next(
                (line for line in status.splitlines() if line.startswith("Uid:")),
                "",
            )
            parts = uid_line.split()
            if len(parts) < 2 or int(parts[1]) != uid:
                continue
            task_path = os.path.join(entry.path, "task")
            try:
                tasks += sum(1 for _ in os.scandir(task_path))
            except OSError:
                tasks += 1
        headroom = max(proc_cap, 1024)
        return max(proc_cap, tasks + headroom)
    except Exception:
        return max(proc_cap, 1024)


def _user_frames(exc):
    """Return the traceback frames whose filename equals
    :data:`_USER_SOURCE_NAME` — i.e. frames executing the user's
    own source. Filtering by filename keeps runner-internal frames
    (``_python_runner.py`` itself, pandas, etc.) out of the
    surfaced traceback. Preserves source order so the parent can
    print a recognizable user-side stack."""
    frames = []
    tb = exc.__traceback__
    walked = 0
    while tb is not None and walked < _MAX_TRACEBACK_WALK:
        co = tb.tb_frame.f_code
        if co.co_filename == _USER_SOURCE_NAME:
            line = traceback.linecache.getline(_USER_SOURCE_NAME, tb.tb_lineno).strip()
            frames.append(
                {
                    "lineno": tb.tb_lineno,
                    "func": co.co_name,
                    "line": line[:_MAX_LINE_CHARS],
                }
            )
            if len(frames) >= _MAX_FRAMES:
                break
        tb = tb.tb_next
        walked += 1
    return frames


def _write_user_error(
    error_path,
    *,
    exc=None,
    exception_type=None,
    frames=None,
    failure_stage=None,
):
    """Serialise a safely filtered error into the error file.

    Safe to call with ``error_path=None`` (no-op) so direct
    test invocations without an --error path continue to work.
    Failure to write the file is not propagated — the runner's
    exit code is the authoritative signal; this file is the
    *detail* the parent surfaces when available.

    File is opened ``O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW``
    so the runner only creates a fresh file. If user code
    pre-plants the path (with their own exfil payload), this
    open fails with ``FileExistsError`` and the runner's
    diagnostic line lands in stderr; the parent's reader rejects
    the planted file via its own ``O_NOFOLLOW`` + ``fstat``
    checks anyway. Note: ``str(exc)`` / ``exc.args`` is
    deliberately NOT serialised — see module docstring.
    """
    if not error_path:
        return
    if exc is not None and exception_type is None:
        exception_type = type(exc).__name__
    if exc is not None and frames is None:
        frames = _user_frames(exc)
    payload = {
        "exception_type": exception_type or "Error",
        "frames": frames or [],
        "failure_stage": failure_stage,
        "error_code": (
            errno.errorcode.get(exc.errno)
            if isinstance(exc, OSError) and exc.errno is not None
            else None
        ),
    }
    try:
        fd = os.open(
            error_path,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
            0o600,
        )
        with os.fdopen(fd, "w") as f:
            json.dump(payload, f)
    except OSError as e:
        # Diagnostic only — the parent still sees the exit code
        # and falls back to its generic message if the file is
        # missing or malformed.
        print(f"[runner] failed to write error file: {e}", file=sys.stderr)


def _run_user_code(source_code, namespace):
    """Compile + run user source in the given namespace. Split
    into its own helper so the linter rule banning the Python
    ``exec`` builtin at file scope is unambiguous; this is the
    only way to execute user-supplied Python source dynamically.

    The compiled filename is pinned to :data:`_USER_SOURCE_NAME`
    so :func:`_user_frames` can identify user frames by filename."""
    runner = getattr(__builtins__, "exec", None)
    if runner is None:
        # __builtins__ may be a dict in some embedded contexts.
        runner = __builtins__["exec"]  # type: ignore[index]
    compiled = compile(source_code, _USER_SOURCE_NAME, "exec")
    runner(compiled, namespace)


def _validate_transform_signature(transform_fn) -> bool:
    """Return True when ``transform`` matches Lodge's runtime ABI."""
    try:
        signature = inspect.signature(transform_fn)
    except (TypeError, ValueError):
        return False
    params = list(signature.parameters.values())
    if len(params) != 1:
        return False
    param = params[0]
    return (
        param.name == "inputs"
        and param.kind is inspect.Parameter.POSITIONAL_OR_KEYWORD
        and param.default is inspect.Parameter.empty
    )


# Bytes of the output frame converted to Arrow at a time. Converting the whole
# frame at once holds a second full copy next to the pandas one, which is what
# ran out of memory on outputs with large text cells (row sources naming
# thousands of input rows each).
_OUTPUT_WRITE_SLICE_BYTES = 64 * 1024 * 1024


def _write_output(result, output_path) -> None:
    """Write ``result`` to parquet a slice at a time, under one schema.

    The schema is inferred from the whole frame (one column converted at a
    time, so types widen exactly as a whole-frame write would), and a slice
    whose column is all null is still written with the column's real type.
    """
    import pyarrow as pa
    import pyarrow.parquet as pq

    schema = pa.Schema.from_pandas(result, preserve_index=False)
    row_bytes = int(result.memory_usage(index=False, deep=True).sum()) // max(1, len(result))
    slice_rows = max(1, _OUTPUT_WRITE_SLICE_BYTES // max(1, row_bytes))
    with pq.ParquetWriter(output_path, schema) as writer:
        for start in range(0, len(result.index), slice_rows):
            chunk = result.iloc[start : start + slice_rows]
            writer.write_table(pa.Table.from_pandas(chunk, schema=schema, preserve_index=False))


def _main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", required=True)
    parser.add_argument("--source", required=True)
    parser.add_argument("--inputs", required=True)
    # Optional so direct test invocations without an --error path
    # continue to work. The executor always passes it on real
    # transform runs.
    parser.add_argument("--error", required=False, default=None)
    parser.add_argument("--memory-mb", type=int, default=1024)
    parser.add_argument("--cpu-seconds", type=int, default=60)
    parser.add_argument("--file-mb", type=int, default=128)
    parser.add_argument("--proc-cap", type=int, default=64)
    args = parser.parse_args()

    # Read + prime linecache with the user's source BEFORE setting
    # resource limits, so a tiny syntax-error transform fails with
    # the right exit code (4) rather than tripping RLIMIT_AS on
    # the linecache machinery itself. ``linecache`` is
    # how :func:`_user_frames` extracts the offending line text by
    # lineno; without the prime, looking up ``<transform>`` returns
    # an empty string because it's not a real file on disk.
    #
    # The cache entry is process-scoped — fine because the runner
    # is invoked as a fresh subprocess per transform run. If the
    # runner is ever refactored to be a long-lived worker, this
    # entry must be cleared per run (else frame text from a
    # previous transform leaks into a later one's error report).
    try:
        with open(args.source) as f:
            source_code = f.read()
        linecache.cache[_USER_SOURCE_NAME] = (
            len(source_code),
            None,
            source_code.splitlines(keepends=True),
            _USER_SOURCE_NAME,
        )
    except OSError as e:
        print(f"[runner] failed to read source: {e}", file=sys.stderr)
        _write_user_error(args.error, exc=e, failure_stage="source_read")
        return 5

    _set_resource_limits(
        memory_mb=args.memory_mb,
        cpu_seconds=args.cpu_seconds,
        file_mb=args.file_mb,
        proc_cap=args.proc_cap,
    )

    # Heavy imports happen AFTER limits land.
    try:
        import pandas as pd

        try:
            import pyarrow as pa

            pa.set_cpu_count(1)
            pa.set_io_thread_count(1)
        except Exception as e:  # noqa: BLE001
            print(f"[runner] pyarrow thread cap not applied: {e}", file=sys.stderr)
    except ImportError as e:
        print(f"[runner] pandas import failed: {e}", file=sys.stderr)
        _write_user_error(args.error, exc=e, failure_stage="dependency_import")
        return 5

    try:
        with open(args.inputs) as f:
            inputs_meta = json.load(f)
        loaded = {}
        for entry in inputs_meta:
            loaded[entry["name"]] = pd.read_parquet(entry["path"])
    except Exception as e:  # noqa: BLE001
        print(f"[runner] failed to load inputs: {e}", file=sys.stderr)
        _write_user_error(args.error, exc=e, failure_stage="input_load")
        return 5

    namespace = {"__name__": "__transform__", "__builtins__": __builtins__}
    try:
        _run_user_code(source_code, namespace)
    except SyntaxError as e:
        # SyntaxError raises before any user frame executes, so
        # the traceback has no <transform> frame to filter. Build
        # a single synthetic frame from the SyntaxError's lineno
        # and text so the parent can still show the offending line.
        print(f"[runner] syntax error in source: {e}", file=sys.stderr)
        synthetic_frames = []
        if e.lineno is not None:
            synthetic_frames.append(
                {
                    "lineno": e.lineno,
                    "func": "<module>",
                    "line": (e.text or "").strip()[:_MAX_LINE_CHARS],
                }
            )
        _write_user_error(
            args.error,
            exception_type=type(e).__name__,
            frames=synthetic_frames,
        )
        return 4
    except Exception as e:  # noqa: BLE001
        print(
            f"[runner] source raised at compile/exec: {type(e).__name__}: {e}",
            file=sys.stderr,
        )
        _write_user_error(args.error, exc=e)
        return 4

    transform_fn = namespace.get("transform")
    if not callable(transform_fn):
        print(
            "[runner] source must define `def transform(inputs): ...`",
            file=sys.stderr,
        )
        _write_user_error(
            args.error,
            exception_type="MissingTransformFunction",
            frames=[],
        )
        return 2
    if not _validate_transform_signature(transform_fn):
        print(
            "[runner] transform function must have exact signature "
            '`def transform(inputs): ...`; use inputs["<input_name>"] '
            "for upstream DataFrames",
            file=sys.stderr,
        )
        _write_user_error(
            args.error,
            exception_type="InvalidTransformSignature",
            frames=[],
        )
        return 2

    try:
        result = transform_fn(loaded)
    except Exception as e:  # noqa: BLE001
        print(
            f"[runner] transform() raised: {type(e).__name__}: {e}",
            file=sys.stderr,
        )
        _write_user_error(args.error, exc=e)
        return 4

    if not isinstance(result, pd.DataFrame):
        print(
            f"[runner] transform() must return a pandas DataFrame, got {type(result).__name__}",
            file=sys.stderr,
        )
        _write_user_error(
            args.error,
            exception_type="InvalidTransformReturn",
            frames=[],
        )
        return 3

    try:
        _write_output(result, args.output)
    except Exception as e:  # noqa: BLE001
        print(f"[runner] failed to write output: {e}", file=sys.stderr)
        _write_user_error(args.error, exc=e, failure_stage="output_write")
        return 5

    return 0


if __name__ == "__main__":
    sys.exit(_main())
