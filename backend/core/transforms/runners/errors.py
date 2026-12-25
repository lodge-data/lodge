"""Shared helpers for surfacing sandbox-runner failures.

The Python executor invokes a subprocess runner. On a user-
attributable failure the runner writes a structured JSON file
to ``--error PATH``; the parent reads it back and builds a
caller-facing message that includes the user's exception class
name and the line in their own source that raised.

This module centralizes filtering rules and the structured-error parser
shared by transform execution, tests, and debugging.

Schema produced by the runners::

    {
      "exception_type": str,    # Python-identifier-validated
      "failure_stage": str,     # optional identifier, e.g. manifest_write
      "error_code": str,        # optional errno name, e.g. ENOSPC
      "frames": [
        {"lineno": int, "func": str, "line": str},
        ...
      ]
    }

**Why no ``message`` field**: the runner subprocess hosts
arbitrary user code that can ``raise ValueError(secret_bytes)``
where ``secret_bytes`` was read from a path the api uid can see
(``/proc/<api_pid>/environ``, ``.env``, etc.). Surfacing
``str(exc)`` from user-raised exceptions therefore turns the
HTTP response body into an in-band exfil channel for api-process
secrets like ``LODGE_SECRET_KEY`` and ``DATABASE_URL``. The
``unshare --net`` sandbox blocks network exfil but not the HTTP
response that the user themselves triggers. The countermeasure
is to drop the message text entirely; users still see exception
class + line number + the line of their own source that raised,
which is enough to fix the transform.

**Why class name, stage, error code, and func name are still safe**: all are
validated against a Python-identifier regex at parse time. User
code can mutate ``type(exc).__name__`` or ``func.__code__`` to
embed arbitrary bytes, but the regex (``^[A-Za-z_][A-Za-z0-9_]*$``
+ length cap) rejects anything that isn't a real identifier and
falls back to a safe placeholder.

**Why frame line text is safe**: ``traceback.linecache`` returns
text from the user's own source file, which they wrote at
transform-edit time. They cannot smuggle runtime values into a
specific source line; the file content is static once saved.
"""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Optional, TypedDict

logger = logging.getLogger(__name__)


# Hard caps on the parsed payload. The runner already truncates;
# this is defence-in-depth against a corrupt or attacker-planted
# error file. Aligned with the runner-side caps so a clean error
# file passes through unchanged.
_MAX_LINE_CHARS = 256
_MAX_FRAMES = 32
# Tight cap on identifier-shaped fields. Python's grammar permits
# arbitrarily long identifiers, but anything past ~64 chars is
# vanishingly rare in real code — keep the cap tight so a
# bytewise-encoded payload smuggled past the regex (e.g. a long
# all-alphanumeric class name) still has a low bandwidth bound.
_MAX_IDENT_CHARS = 64

# Python-identifier regex used to validate ``exception_type`` and
# the ``func`` field of every frame. Anything that doesn't match
# falls back to a safe placeholder so attacker code can't smuggle
# bytes via ``type(exc).__name__`` / ``co_name`` mutation tricks.
_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

# Default values used when an incoming field fails validation.
# Surfacing these placeholders is intentional: an obviously-fake
# class/func name in the response signals "the runner's report
# was malformed" rather than silently hiding it.
_DEFAULT_EXCEPTION_TYPE = "Exception"
_DEFAULT_FUNC_NAME = "?"


# Runner exit codes that produce a structured error file. Single
# source of truth for the call sites that key off it
# (execution.python / debug / execution.tests).
# User-attributable failures may include filtered user-source frames.
USER_ATTRIBUTABLE_EXIT_CODES: frozenset[int] = frozenset({2, 3, 4})
# System I/O failures include only identifier-validated type, stage, and errno.
# This never includes exception messages or runtime values.
STRUCTURED_ERROR_EXIT_CODES: frozenset[int] = USER_ATTRIBUTABLE_EXIT_CODES | {5}
# Exception classes a runner reports when it hit its address-space limit:
# Python's own allocator and pyarrow's.
OUT_OF_MEMORY_EXCEPTIONS: frozenset[str] = frozenset({"MemoryError", "ArrowMemoryError"})


def _safe_identifier(value: object, default: str) -> str:
    """Return ``value`` if it's a Python-identifier-shaped string
    within the length cap, else ``default``. Rejects empty,
    overlong, or pattern-busting input — the latter is how user
    code would attempt to smuggle exfil bytes through the
    ``exception_type`` or ``func`` fields."""
    if not isinstance(value, str):
        return default
    if len(value) > _MAX_IDENT_CHARS:
        return default
    if not _IDENT_RE.match(value):
        return default
    return value


class RunnerFrame(TypedDict):
    lineno: int
    func: str
    line: str


class RunnerError(TypedDict, total=False):
    exception_type: str
    frames: list[RunnerFrame]
    failure_stage: str
    error_code: str


def system_error_detail(
    error: BaseException | str,
    failure_stage: str,
    *,
    error_code: str | None = None,
) -> RunnerError:
    """Build a message-free structured detail for trusted system failures."""
    detail: RunnerError = {
        "exception_type": type(error).__name__ if isinstance(error, BaseException) else error,
        "failure_stage": failure_stage,
        "frames": [],
    }
    if error_code is not None:
        detail["error_code"] = error_code
    return detail


def read_runner_error(error_path: Path) -> Optional[RunnerError]:
    """Return the parsed + validated error file, or ``None`` if
    it doesn't exist, is unreadable, malformed, or fails the
    safety checks below.

    The runner's exit code is the authoritative failure signal;
    the JSON file is a *detail attachment*. A missing or broken
    file falls back silently to the executor's generic message
    rather than masking the underlying failure.

    Safety checks (defence against user code that pre-populates
    the file before the runner overwrites it):

    - File must be a regular file (not a symlink, not a fifo).
      The parent constructs ``error_path`` inside its own tmpdir
      so a symlink there would only arise if the runner's user
      code planted it. ``O_NOFOLLOW`` enforces this at open time.
    - ``exception_type``, ``failure_stage``, ``error_code``, and per-frame
      ``func`` must be Python-
      identifier-shaped, else they're replaced with safe
      placeholders. Without this, attacker code that mutates
      ``type(exc).__name__`` or ``co_name`` could smuggle bytes
      through those fields.
    - ``message`` is not surfaced at all — the runner does not
      write it and the parser does not read it. See the module
      docstring for the rationale.
    """
    import os

    try:
        # O_NOFOLLOW: refuse to follow a symlink at the error
        # path. O_RDONLY: read-only. The runner's user code can
        # write the path with any open(2) call, but a symlink
        # planted by user code (e.g. pointing /etc/passwd at the
        # error path before the runner runs) is rejected here
        # before we even decode JSON.
        fd = os.open(error_path, os.O_RDONLY | os.O_NOFOLLOW)
    except FileNotFoundError:
        return None
    except OSError as exc:
        logger.warning("could not open runner error file %s: %s", error_path, exc)
        return None
    try:
        st = os.fstat(fd)
        # S_ISREG: must be a regular file. Fifos / sockets /
        # device nodes are pathological inputs that user code
        # could not normally create inside our tmpdir but the
        # check is cheap.
        import stat as _stat

        if not _stat.S_ISREG(st.st_mode):
            logger.warning("runner error file %s is not a regular file", error_path)
            return None
        with os.fdopen(fd, "r") as f:
            raw = f.read()
    except OSError as exc:
        logger.warning("could not read runner error file %s: %s", error_path, exc)
        try:
            os.close(fd)
        except OSError:
            pass
        return None
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        logger.warning("runner error file %s is not valid JSON: %s", error_path, exc)
        return None
    if not isinstance(data, dict):
        return None
    frames_in = data.get("frames") or []
    safe_frames: list[RunnerFrame] = []
    if isinstance(frames_in, list):
        for entry in frames_in[:_MAX_FRAMES]:
            if not isinstance(entry, dict):
                continue
            try:
                lineno = int(entry.get("lineno", 0))
            except (TypeError, ValueError):
                lineno = 0
            func = _safe_identifier(entry.get("func"), _DEFAULT_FUNC_NAME)
            # Frame line text is the user's own source (read by
            # the runner from ``linecache``). They wrote it at
            # transform-edit time and can't smuggle runtime
            # values into a specific line of static source.
            line = str(entry.get("line", ""))[:_MAX_LINE_CHARS]
            safe_frames.append({"lineno": lineno, "func": func, "line": line})
    result: RunnerError = {
        "exception_type": _safe_identifier(data.get("exception_type"), _DEFAULT_EXCEPTION_TYPE),
        "frames": safe_frames,
    }
    failure_stage = _safe_identifier(data.get("failure_stage"), "")
    if failure_stage:
        result["failure_stage"] = failure_stage
    error_code = _safe_identifier(data.get("error_code"), "")
    if error_code:
        result["error_code"] = error_code
    return result


def format_user_error(
    base_message: str,
    detail: Optional[RunnerError],
) -> str:
    """Build the caller-facing message for the executor exception.

    ``base_message`` is the executor's stable static text (e.g.
    "user code raised an exception"). When the runner wrote a
    detail file, the formatter appends:

      - ``: <ExceptionType>``  (validated identifier, see
        :func:`_safe_identifier` — never attacker-controlled bytes)
      - `` during <failure_stage> [<error_code>]`` when the runner
        identifies a system failure without exposing its message
      - ``  at line N in <func>: <line text>`` for each user
        frame (line text is the user's own source, capped)

    When ``detail`` is ``None`` the function returns
    ``base_message`` plus a "see server logs" tail so operators
    still know where to look on system-level failures.

    The exception's ``str(exc)`` / ``args`` is deliberately not
    surfaced — user code controls those at runtime and can embed
    bytes read from ``/proc/<api_pid>/environ`` etc. See module
    docstring for the full rationale.
    """
    if detail is None:
        return f"{base_message}; see server logs"
    exc_type = _safe_identifier(detail.get("exception_type"), _DEFAULT_EXCEPTION_TYPE)
    head = f"{base_message}: {exc_type}"
    failure_stage = _safe_identifier(detail.get("failure_stage"), "")
    if failure_stage:
        head += f" during {failure_stage}"
    error_code = _safe_identifier(detail.get("error_code"), "")
    if error_code:
        head += f" [{error_code}]"
    frames = detail.get("frames") or []
    if not frames:
        return head
    frame_lines = []
    for frame in frames[:_MAX_FRAMES]:
        lineno = frame.get("lineno") or 0
        func = _safe_identifier(frame.get("func"), _DEFAULT_FUNC_NAME)
        line = (frame.get("line") or "").strip()[:_MAX_LINE_CHARS]
        suffix = f": {line}" if line else ""
        frame_lines.append(f"  at line {lineno} in {func}{suffix}")
    return head + "\n" + "\n".join(frame_lines)


__all__ = [
    "RunnerError",
    "RunnerFrame",
    "format_user_error",
    "read_runner_error",
    "system_error_detail",
]
