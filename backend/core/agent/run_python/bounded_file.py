"""Bound memory before reading an agent session file."""

from __future__ import annotations

import os
import stat
from pathlib import Path


class SessionFileReadError(ValueError):
    """The file cannot be read safely as one in-memory value."""


class SessionFileTooLarge(SessionFileReadError):
    """The file exceeds the caller's byte budget."""


def read_bounded_file(path: Path, *, max_bytes: int) -> bytes:
    """Read one unchanged regular file, refusing oversized or changing files."""
    if max_bytes < 0:
        raise ValueError("max_bytes must not be negative")
    with path.open("rb") as source:
        before = os.fstat(source.fileno())
        if not stat.S_ISREG(before.st_mode):
            raise SessionFileReadError("The session path is not a regular file.")
        if before.st_size > max_bytes:
            raise SessionFileTooLarge("The session file exceeds the byte limit.")
        # One extra byte detects a file growing after fstat, without allowing
        # an unbounded read even if another process is still writing to it.
        data = source.read(before.st_size + 1)
        after = os.fstat(source.fileno())
        if len(data) > max_bytes or after.st_size > max_bytes:
            raise SessionFileTooLarge("The session file exceeds the byte limit.")
        if (
            len(data) != before.st_size
            or before.st_size != after.st_size
            or before.st_mtime_ns != after.st_mtime_ns
        ):
            raise SessionFileReadError("The session file changed while being read; try again.")
        return data
